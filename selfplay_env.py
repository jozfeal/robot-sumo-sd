from contextlib import ExitStack

import gymnasium as gym
import numpy as np
from pettingzoo import ParallelEnv
from stable_baselines3.common.vec_env import VecEnv

from ring import open_ring


class SelfMatch(ParallelEnv):
    metadata = {"name": "sumo_selfplay_v1", "render_modes": []}
    possible_agents = ["blue", "red"]

    def __init__(self, seed, arena, count, speedup, watch, folder):
        self.settings = (seed, arena, count, speedup, watch, folder)
        self.session = ExitStack()
        self.ring = None
        self.next_start = None
        self.agents = []
        self.spaces = {name: gym.spaces.Dict({"obs": gym.spaces.Box(-np.inf, np.inf, (21,), np.float32)})
                       for name in self.possible_agents}
        self.actions = {name: gym.spaces.MultiDiscrete([3, 3]) for name in self.possible_agents}

    def observation_space(self, agent):
        return self.spaces[agent]

    def action_space(self, agent):
        return self.actions[agent]

    def views(self, frames):
        views = {}
        for name, frame in zip(self.order, frames):
            values = np.asarray(frame["obs"], dtype=np.float32)
            scale = np.asarray(frame["obs_scale"], dtype=np.float32)
            views[name] = {"obs": values / scale}
        return views

    def reset(self, seed=None, options=None):
        if self.next_start is not None and seed is None:
            frames = self.next_start
            self.next_start = None
        else:
            self.close()
            if seed is not None:
                self.settings = (int(seed), *self.settings[1:])
            self.ring = self.session.enter_context(open_ring("winloss_selfplay", *self.settings))
            if self.ring.num_envs != 2:
                raise ValueError("Self-play needs both robots connected")
            frames, _ = self.ring.reset()
            # Godot can send Red first, so check the player ID.
            self.order = [self.possible_agents[int(frame["player"][0])] for frame in frames]
            if set(self.order) != set(self.possible_agents):
                raise ValueError("Missing Blue or Red observations")
            self.wires = [list(heads) for heads in self.ring.action_spaces]
            if any(set(heads) != {"left_wheel", "right_wheel"} for heads in self.wires):
                raise ValueError("Self-play needs two wheel controls per robot")
        self.agents = self.possible_agents.copy()
        return self.views(frames), {name: {} for name in self.agents}

    def send_actions(self, actions):
        wire = []
        for name, keys in zip(self.order, self.wires):
            left, right = actions[name]
            move = {"left_wheel": int(left), "right_wheel": int(right)}
            wire.append([move[key] for key in keys])
        self.ring.step_send(wire, order_ij=True)

    def receive_step(self):
        frames, values, done, details = self.ring.step_recv()
        infos = dict(zip(self.order, details))
        if any(done):
            if not all(done):
                raise RuntimeError("The robots ended different rounds")
            self.next_start = frames
            frames = [infos[name].pop("final_observation") for name in self.order]
            self.agents = []
        observations = self.views(frames)
        rewards = dict(zip(self.order, map(float, values)))
        terminated = dict(zip(self.order, map(bool, done)))
        return observations, rewards, terminated, {name: False for name in self.order}, infos

    def step(self, actions):
        if not actions:
            self.agents = []
            return {}, {}, {}, {}, {}
        self.send_actions(actions)
        return self.receive_step()

    def close(self):
        self.session.close()
        self.ring = None
        self.next_start = None
        self.agents = []


class SelfplayArenas(VecEnv):
    """PPO sees Blue, Red, Blue, Red. Each pair shares a ring."""

    def __init__(self, matches):
        self.matches = matches
        super().__init__(2 * len(matches), matches[0].observation_space("blue"),
                         matches[0].action_space("blue"))

    def reset(self):
        views = []
        for arena, match in enumerate(self.matches):
            obs, infos = match.reset(seed=self._seeds[2 * arena], options=self._options[2 * arena])
            for side, name in enumerate(("blue", "red")):
                views.append(obs[name]["obs"])
                self.reset_infos[2 * arena + side] = infos[name]
        self._reset_seeds()
        self._reset_options()
        return {"obs": np.stack(views)}

    def step_async(self, actions):
        for arena, match in enumerate(self.matches):
            match.send_actions({"blue": actions[2 * arena], "red": actions[2 * arena + 1]})

    def step_wait(self):
        views, rewards, dones, details = [], [], [], []
        for arena, match in enumerate(self.matches):
            obs, points, ended, truncated, infos = match.receive_step()
            finished = ended["blue"] or truncated["blue"]
            if finished:
                terminal = obs
                obs, reset_infos = match.reset()
            for side, name in enumerate(("blue", "red")):
                info = infos[name]
                info["TimeLimit.truncated"] = truncated[name] and not ended[name]
                info["arena"] = arena + 1
                if finished:
                    info["terminal_observation"] = terminal[name]
                    self.reset_infos[2 * arena + side] = reset_infos[name]
                views.append(obs[name]["obs"])
                rewards.append(points[name])
                dones.append(finished)
                details.append(info)
        return ({"obs": np.stack(views)}, np.asarray(rewards, dtype=np.float32),
                np.asarray(dones, dtype=bool), details)

    def close(self):
        with ExitStack() as stack:
            for match in self.matches:
                stack.callback(match.close)

    def get_attr(self, attr_name, indices=None):
        if attr_name == "render_mode":
            return [None for _ in self._get_indices(indices)]
        return [getattr(self.matches[index // 2], attr_name) for index in self._get_indices(indices)]

    def set_attr(self, attr_name, value, indices=None):
        for index in self._get_indices(indices):
            setattr(self.matches[index // 2], attr_name, value)

    def env_method(self, method_name, *args, indices=None, **kwargs):
        return [getattr(self.matches[index // 2], method_name)(*args, **kwargs)
                for index in self._get_indices(indices)]

    def env_is_wrapped(self, wrapper_class, indices=None):
        return [False for _ in self._get_indices(indices)]
