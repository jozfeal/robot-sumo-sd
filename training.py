import argparse
import os
import signal
import sys
from contextlib import closing, contextmanager
from functools import partial
from pathlib import Path
from zipfile import is_zipfile

import torch
from stable_baselines3.common.vec_env import VecMonitor

from ring import RECORDINGS
from scores import ROUND_LIMIT, RoundLog, TrainingEarlyStopping
from selfplay_env import SelfMatch, SelfplayArenas
from sumo_env import BlueTrainingEnv, SumoArenas, SumoMatch, WinningMovesEnv


DEFAULT_RUN = {"shaped": "blue", "winloss": "blue-winloss", "selfplay": "blue-selfplay"}


@contextmanager
def run_lock(folder):
    # Watch mode writes to the same checkpoint.
    with (folder / "run.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):
            raise ValueError(f"{folder.name} is already running") from None
        yield


def options(mode, watch):
    parser = argparse.ArgumentParser(description=f"Train Blue ({mode})")
    names = parser.add_mutually_exclusive_group()
    names.add_argument("--new-run", metavar="NAME")
    names.add_argument("--resume-run", metavar="NAME")
    parser.add_argument("--envs", type=int, default=1 if mode == "shaped" else 4)
    parser.add_argument("--speedup", type=float, default=4)
    parser.set_defaults(fresh=False, save_wins=False, from_model=None,
                        early_stop_patience=0, early_stop_min_delta=0.0)
    if mode == "shaped":
        names.add_argument("--fresh", action="store_true", help="use blue-reward-only")
        parser.add_argument("--save-wins", action="store_true", help="log moves from new wins")
    if mode != "winloss":
        parser.add_argument("--from-model", type=Path, metavar="ZIP")
    else:
        parser.add_argument("--early-stop-patience", "--early_stop_patience", type=int,
                            help="timesteps without improvement, 0 turns this off")
        parser.add_argument("--early-stop-min-delta", "--early_stop_min_delta", type=float)
    args = parser.parse_args()
    if args.envs < 1:
        parser.error("--envs must be at least 1")
    if not 1 <= args.speedup * 60 < 2**31:
        parser.error(f"Invalid simulation speed: {args.speedup:g}x")
    if args.early_stop_patience < 0 or args.early_stop_min_delta < 0:
        parser.error("Early stopping values can't be negative")
    if args.from_model and (args.resume_run or (mode == "shaped" and not args.new_run)):
        parser.error("Use --from-model with --new-run NAME")
    if watch and sys.platform.startswith("linux") and not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
        parser.error("Watch mode needs a desktop session")
    return args


def run_folder(mode, args):
    name = args.new_run or args.resume_run or DEFAULT_RUN[mode]
    if args.fresh:
        name = "blue-reward-only"
    if name in (".", "..") or Path(name).name != name or "" in (args.new_run, args.resume_run):
        raise ValueError("Use a folder name")
    folder = RECORDINGS / name
    if folder.exists() and args.new_run:
        raise ValueError(f"{name} exists. Use --resume-run {name}")
    if folder.exists() or args.resume_run:
        if args.from_model:
            raise ValueError("Pick a new run name for that copy")
        if not (folder / "stats.csv").is_file() or not (folder / "blue_latest.zip").is_file():
            raise ValueError(f"Missing blue_latest.zip or stats.csv in {folder}")
    else:
        if mode == "selfplay" and not args.from_model:
            args.from_model = RECORDINGS / "blue-winloss/blue_latest.zip"
        if args.from_model:
            args.from_model = args.from_model.expanduser().resolve()
            if not is_zipfile(args.from_model):
                raise ValueError(f"Can't load {args.from_model}")
        folder.mkdir(parents=True)
    return folder


def open_arenas(mode, folder, watch, args, rounds):
    def make_arena(index):
        seed = (202 + rounds + index * 100_001) % 500_000_000
        settings = (seed, index + 1, args.envs, args.speedup, watch, folder)
        if mode == "selfplay":
            return SelfMatch(*settings)
        match = SumoMatch(*settings, shaped=mode == "shaped")
        if args.save_wins:
            return WinningMovesEnv(match, folder / "winning-moves")
        return BlueTrainingEnv(match)

    if mode == "selfplay":
        return VecMonitor(SelfplayArenas([make_arena(i) for i in range(args.envs)]))
    if args.save_wins:
        (folder / "winning-moves").mkdir(exist_ok=True)
    arenas = SumoArenas([partial(make_arena, i) for i in range(args.envs)])
    return VecMonitor(arenas, info_keywords=("red_opponent",))


def train(mode, args, log, env, load_blue):
    model = load_blue(env, log.checkpoint, args.from_model)
    rounds = log.scores.round
    saved = getattr(model, "sumo_round", 0)
    if saved > rounds:
        raise ValueError(f"Save is at round {saved:,} but stats.csv ends at {rounds:,}")
    if saved < rounds:
        print(f"Last model save at {saved:,}. Scores go up to {rounds:,}.")
    if mode == "selfplay":
        print("Both sides train the same Blue. Scores follow the blue side.")
    else:
        log.stages = env.get_attr("match")[0].stages
        env.set_attr("opponent_stage", model.sumo_stage)
        print(f"Red stage: {log.stages[model.sumo_stage]}")

    log.init_callback(model)
    stop = None
    if args.early_stop_patience:
        stop = TrainingEarlyStopping(log, args.early_stop_patience, args.early_stop_min_delta)
    if not log.checkpoint.exists():
        log.save()
    print(f"Training in {args.envs} arenas at {args.speedup:g}x. Next round {rounds + 1:,}.")
    print(f"Model and scores: {log.checkpoint.parent}", flush=True)
    try:
        # PPO counts steps. RoundLog stops us at a million matches.
        while log.scores.round < ROUND_LIMIT:
            model.learn(total_timesteps=1_000_000, reset_num_timesteps=False,
                        callback=[log, stop] if stop else log)
            if stop and stop.stopped:
                break
    finally:
        log.save()
        print(f"Saved Blue to {log.checkpoint}", flush=True)


def run(mode, watch, load_blue):
    args = options(mode, watch)
    torch.set_num_threads(1)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    folder = None
    try:
        folder = run_folder(mode, args)
        with run_lock(folder), (folder / "stats.csv").open("a+", newline="") as file:
            log = RoundLog(folder, file, mode, args.envs)
            if log.scores.round >= ROUND_LIMIT:
                print(f"Finished {ROUND_LIMIT:,} matches.")
                return
            with closing(open_arenas(mode, folder, watch, args, log.scores.round)) as env:
                train(mode, args, log, env, load_blue)
    except KeyboardInterrupt:
        if folder and (folder / "blue_latest.zip").exists():
            print(f"Stopped. To continue, use --resume-run {folder.name}.")
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(str(error))
