"""Train Blue with movement rewards against scripted Red."""

import shutil

from stable_baselines3 import PPO

from blue_inputs import add_motion_inputs
from training import run


def load_blue(env, checkpoint, source):
    if not checkpoint.exists() and source is None:
        model = PPO("MultiInputPolicy", env, n_steps=256, batch_size=64, ent_coef=0.01, device="cpu")
        model.sumo_scaled_inputs = True
        model.sumo_stage = 0
    else:
        path = source or checkpoint
        model = PPO.load(path, device="cpu", tensorboard_log=None, verbose=0, n_envs=env.num_envs)
        if source is None and getattr(model, "sumo_reward_setup", "shaped") != "shaped":
            raise ValueError("Use the trainer that made this save")
        if model.observation_space["obs"].shape == (13,):
            if path == checkpoint:
                backup = checkpoint.with_name("blue_latest_13inputs.zip")
                if not backup.exists():
                    shutil.copy2(path, backup)
            add_motion_inputs(model, env)
        else:
            env.set_attr("scaled_inputs", getattr(model, "sumo_scaled_inputs", True))
            model.set_env(env)
        if source:
            model.sumo_round = 0
            print(f"Starting from {source} with a new scoreboard.")
    model.sumo_reward_setup = "shaped"
    model.sumo_stage = getattr(model, "sumo_stage", 2 if getattr(model, "sumo_full_speed", False) else 1)
    model.sumo_stage_rounds = getattr(model, "sumo_stage_rounds", 0)
    model.sumo_stage_wins = getattr(model, "sumo_stage_wins", 0)
    return model


def run_cli(watch=False):
    run("shaped", watch, load_blue)


if __name__ == "__main__":
    run_cli()
