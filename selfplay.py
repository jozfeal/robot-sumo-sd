"""Play two frozen copies of your saved Blue."""

import argparse
import csv
import os
from pathlib import Path
import shutil
import signal
import sys
import tempfile
from contextlib import closing

import torch
from stable_baselines3 import PPO

from ring import RECORDINGS
from scores import Scores
from selfplay_env import SelfMatch, SelfplayArenas


def run_test(model, folder, args, watch):
    matches = [SelfMatch(args.seed + i * 100_001, i + 1, args.envs, args.speedup, watch, folder)
               for i in range(args.envs)]
    scores = Scores()
    path = folder / "stats.csv"
    with closing(SelfplayArenas(matches)) as env, path.open("w", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["round", "arena", "seed_pair", "swapped", "blue_result", "red_result",
                         "wins", "losses", "draws", "win_loss_ratio"])
        obs = env.reset()
        while scores.round < args.rounds:
            actions, _ = model.predict(obs, deterministic=not args.stochastic)
            obs, rewards, done, info = env.step(actions)
            for i in range(0, len(done), 2):
                if not done[i]:
                    continue
                blue, red = info[i], info[i + 1]
                if rewards[i] != -rewards[i + 1]:
                    raise RuntimeError(f"Arena {blue['arena']} gave Blue {rewards[i]} and Red {rewards[i + 1]}")
                scores.add(blue["result"])
                writer.writerow([scores.round, blue["arena"], blue["seed_pair"], blue["swapped"],
                                 blue["result"], red["result"], *scores.counts.values(), scores.ratio()])
                file.flush()
                scores.show(blue["result"], args.rounds)
                if scores.round == args.rounds:
                    break


def run_cli(watch=False):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=RECORDINGS / "blue-winloss/blue_latest.zip")
    parser.add_argument("--rounds", type=int, default=20)
    parser.add_argument("--envs", type=int, default=1 if watch else 4)
    parser.add_argument("--speedup", type=float, default=4)
    parser.add_argument("--seed", type=int, default=202)
    parser.add_argument("--stochastic", action="store_true", help="sample wheel choices instead of taking the most likely")
    args = parser.parse_args()
    if args.rounds < 1 or args.envs < 1:
        parser.error("rounds and envs need to be at least 1")
    args.envs = min(args.envs, args.rounds)
    if not 1 <= args.speedup * 60 < 2**31:
        parser.error(f"Invalid simulation speed: {args.speedup:g}x")
    if watch and sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        parser.error("Watch mode needs a desktop session")
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    folder = None
    try:
        source = args.model.expanduser().resolve()
        if not source.is_file():
            raise ValueError(f"Missing model: {source}")
        RECORDINGS.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix="selfplay-", dir=RECORDINGS))
        snapshot = folder / "blue.zip"
        shutil.copyfile(source, snapshot)
        torch.set_num_threads(1)
        model = PPO.load(snapshot, device="cpu")
        torch.manual_seed(args.seed)
        if model.observation_space["obs"].shape != (21,) or list(model.action_space.nvec) != [3, 3]:
            raise ValueError("Use your 21-input win/loss Blue")
        model.policy.set_training_mode(False)
        print("The same saved Blue controls both colours. Learning is off.", flush=True)
        print(f"Testing {args.rounds} rounds in {args.envs} arenas at {args.speedup:g}x.", flush=True)
        run_test(model, folder, args, watch)
    except KeyboardInterrupt:
        print("Stopped the self-play test.")
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(str(error))
    finally:
        if folder:
            print(f"Test files: {folder}", flush=True)


if __name__ == "__main__":
    run_cli()
