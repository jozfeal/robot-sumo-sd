from contextlib import ExitStack
from uuid import uuid4

import gymnasium as gym
import numpy as np
from pettingzoo import ParallelEnv
from stable_baselines3.common.vec_env import DummyVecEnv

from ring import open_ring


class SumoMatch(ParallelEnv):
    metadata = {"name": "robot_sumo_v1", "render_modes": []}
    possible_agents = ["blue", "red"]

    def __init__(self, seed, arena, count, speedup, watch, folder, shaped=False):
        self.scene = "sumo_arena" if shaped else "winloss_training"
        self.stages = ("stationary", "half_speed", "original" if shaped else "full_speed")
        self.seed = seed
        self.rng = np.random.default_rng(seed)
        self.settings = (arena, count, speedup, watch, folder)
        self.agents = []
        self.session = ExitStack()
        self.ring = None
        self.next_start = None
        self.observations = {
            "blue": gym.spaces.Dict({"obs": gym.spaces.Box(-np.inf, np.inf, (21,), np.float32)}),
            "red": gym.spaces.Box(-1, 1, (2,), np.float32),
        }
        self.actions = {"blue": gym.spaces.MultiDiscrete([3, 3]), "red": gym.spaces.Discrete(3)}

    def action_space(self, agent):
        return self.actions[agent]

    def observation_space(self, agent):
        return self.observations[agent]

    def views(self, frame):
        self.input_scale = np.asarray(frame["obs_scale"], dtype=np.float32)
        return {"blue": {"obs": np.asarray(frame["obs"], dtype=np.float32)},
                "red": np.asarray(frame["red_target"], dtype=np.float32)}

    def reset(self, seed=None, options=None):
        if seed is None and self.next_start is not None:
            frame = self.next_start
            self.next_start = None
        else:
            if seed is not None:
                self.seed = int(seed)
                self.rng = np.random.default_rng(seed)
            elif self.ring is not None:
                self.seed = int(self.rng.integers(500_000_000))
            self.close()
            self.ring = self.session.enter_context(open_ring(self.scene, self.seed, *self.settings))
            heads = self.ring.action_spaces[0]
            if self.ring.num_envs != 1 or set(heads) != {"left_wheel", "right_wheel", "red_mode"}:
                self.close()
                raise ValueError("Missing wheel or Red controls in the ring")
            self.order = list(heads)
            frames, _ = self.ring.reset()
            frame = frames[0]
        self.agents = self.possible_agents.copy()
        return self.views(frame), {"blue": {}, "red": {}}

    def step(self, actions):
        if not actions:
            self.agents = []
            return {}, {}, {}, {}, {}
        self.send_actions(actions)
        return self.receive_step()

    def send_actions(self, actions):
        left, right = actions["blue"]
        moves = {"left_wheel": int(left), "right_wheel": int(right), "red_mode": int(actions["red"])}
        self.ring.step_send([[moves[key] for key in self.order]], order_ij=True)

    def receive_step(self):
        frames, rewards, done, infos = self.ring.step_recv()
        frame, blue = frames[0], infos[0]
        ended = bool(done[0])
        red = {}
        points = {"blue": float(rewards[0]), "red": 0.0}
        if ended:
            # Godot's already moved on. Hang onto the new spawn for reset().
            self.next_start = frame
            frame = blue.pop("final_observation")
            red["result"] = blue.pop("red_result")
            points["red"] = float(blue.pop("red_reward"))
            self.agents = []
        return (self.views(frame), points, {"blue": ended, "red": ended},
                {"blue": False, "red": False}, {"blue": blue, "red": red})

    def close(self):
        self.session.close()
        self.ring = None
        self.agents = []
        self.next_start = None


class BlueTrainingEnv(gym.Env):
    """PPO picks both wheels. Godot drives Red."""

    metadata = {"render_modes": []}

    def __init__(self, match):
        self.match = match
        self.action_space = match.action_space("blue")
        self.observation_space = match.observation_space("blue")
        self.opponent_stage = 0
        self.scaled_inputs = True

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        obs, info = self.match.reset(seed=seed, options=options)
        # no mid-match speed swaps
        self.stage = self.opponent_stage
        return self.blue_view(obs), info["blue"]

    def blue_view(self, obs):
        values = obs["blue"]["obs"]
        if self.scaled_inputs:
            values = values / self.match.input_scale
        return {"obs": values}

    def step(self, action):
        self.send_action(action)
        return self.receive_step()

    def send_action(self, action):
        red_mode = (2, 1, 0)[self.stage]
        self.match.send_actions({"blue": action, "red": red_mode})

    def receive_step(self):
        obs, reward, ended, truncated, info = self.match.receive_step()
        info["blue"]["red_opponent"] = self.match.stages[self.stage]
        return self.blue_view(obs), reward["blue"], ended["blue"], truncated["blue"], info["blue"]

    def close(self):
        self.match.close()


class SumoArenas(DummyVecEnv):
    def step_async(self, actions):
        # Send all the moves before waiting on ring 1.
        for env, move in zip(self.envs, actions):
            env.send_action(move)

    def step_wait(self):
        rewards = np.empty(self.num_envs, dtype=np.float32)
        dones = np.empty(self.num_envs, dtype=bool)
        infos = []
        for index, env in enumerate(self.envs):
            obs, rewards[index], ended, truncated, info = env.receive_step()
            dones[index] = ended or truncated
            info["TimeLimit.truncated"] = truncated and not ended
            if dones[index]:
                info["terminal_observation"] = obs
                obs, self.reset_infos[index] = env.reset()
            self._save_obs(index, obs)
            infos.append(info)
        return self._obs_from_buf(), rewards, dones, infos

    def close(self):
        with ExitStack() as stack:
            for env in self.envs:
                stack.callback(env.close)


class WinningMovesEnv(BlueTrainingEnv):
    """Save the wheel choices from winning rounds."""

    def __init__(self, match, folder):
        super().__init__(match)
        self.folder = folder
        self.moves = []
        self.last_view = None

    def reset(self, *, seed=None, options=None):
        obs, info = super().reset(seed=seed, options=options)
        self.moves.clear()
        self.last_view = obs["obs"].copy()
        return obs, info

    def send_action(self, action):
        super().send_action(action)
        self.moves.append((self.last_view, np.array(action, dtype=np.int64, copy=True)))

    def receive_step(self):
        obs, reward, ended, truncated, info = super().receive_step()
        if ended or truncated:
            if info.get("result") == "win":
                self.save_win(info["red_opponent"])
            self.moves.clear()
        self.last_view = obs["obs"].copy()
        return obs, reward, ended, truncated, info

    def save_win(self, opponent):
        views, wheels = zip(*self.moves)
        path = self.folder / f"win-{uuid4().hex}.npz"
        np.savez_compressed(path, result="win", opponent=opponent,
                            observations=np.stack(views), actions=np.stack(wheels))
