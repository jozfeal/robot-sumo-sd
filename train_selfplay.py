"""Both colours train one copy of Blue."""

import shutil

from stable_baselines3 import PPO

from training import run


def load_blue(env, checkpoint, source):
    if checkpoint.exists():
        model = PPO.load(checkpoint, env=env, device="cpu")
        if getattr(model, "sumo_reward_setup", None) != "winloss-selfplay-v1":
            raise ValueError("This isn't a self-play save")
        return model

    # The other trainer might still be running. Take a copy first.
    folder = checkpoint.parent
    snapshot = folder / "blue_start.zip"
    shutil.copyfile(source, snapshot)
    model = PPO.load(snapshot, env=env, device="cpu")
    model.sumo_reward_setup = "winloss-selfplay-v1"
    model.sumo_starting_steps = model.num_timesteps
    model.sumo_round = 0
    return model


def run_cli(watch=False):
    run("selfplay", watch, load_blue)


if __name__ == "__main__":
    run_cli()
