"""Train Blue with +1 for a win, -1 for a loss and 0 for a draw."""

from stable_baselines3 import PPO

from training import run


def load_blue(env, checkpoint, source):
    if checkpoint.exists():
        model = PPO.load(checkpoint, env=env, device="cpu")
        if getattr(model, "sumo_reward_setup", None) != "winloss-v1":
            raise ValueError("This isn't a win/loss save")
        return model

    # Longer rollouts since there's no reward till the match ends.
    model = PPO("MultiInputPolicy", env, n_steps=1024, batch_size=64,
                gamma=0.999, gae_lambda=0.98, ent_coef=0.01, target_kl=0.02,
                seed=202, device="cpu")
    model.sumo_reward_setup = "winloss-v1"
    model.sumo_stage = 0
    model.sumo_stage_rounds = 0
    model.sumo_stage_wins = 0
    return model


def run_cli(watch=False):
    run("winloss", watch, load_blue)


if __name__ == "__main__":
    run_cli()
