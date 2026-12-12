import csv
from collections import deque
from time import monotonic

from stable_baselines3.common.callbacks import BaseCallback

from early_stopping import EarlyStopping


ROUND_LIMIT = 1_000_000
BASE = ("round", "blue_result", "wins", "losses", "draws")
RESULTS = BASE + ("win_loss_ratio", "opponent", "arena", "reward", "timesteps")
EXTRAS = ("empty_turns", "circle_penalty", "front_hit", "push_reward",
          "approach_reward", "self_exit", "self_exit_penalty")
SHAPED = BASE + ("win_rate_pct", "loss_rate_pct", "draw_rate_pct", "recent_win_pct",
                 "round_seconds", "rounds_per_min", "red_opponent", *EXTRAS, "arena")


def save_blue(model, number, path):
    model.sumo_round = number
    # Keep the last good save till the new one's on disk.
    draft = path.with_suffix(".next.zip")
    model.save(draft)
    draft.replace(path)


class Scores:
    def __init__(self):
        self.round = 0
        self.counts = {"win": 0, "loss": 0, "draw": 0}
        self.recent = deque(maxlen=100)

    def add(self, result):
        self.round += 1
        self.counts[result] += 1
        self.recent.append(result)

    def ratio(self):
        losses = self.counts["loss"]
        return f"{self.counts['win'] / losses:.3f}" if losses else "N/A"

    def show(self, result, limit):
        print(f"Round {self.round:,}/{limit:,} ({result}) | Wins {self.counts['win']:,} | "
              f"Losses {self.counts['loss']:,} | Draws {self.counts['draw']:,} | "
              f"W/L {self.ratio()}", flush=True)

    def read(self, file, columns):
        file.seek(0)
        rows = csv.reader(file)
        header = next(rows, None)
        if header is None:
            csv.writer(file).writerow(columns)
            file.flush()
            return
        if header != list(columns):
            raise ValueError("Wrong stats.csv for this trainer")
        last = 0
        for row in rows:
            last, result = row[:2]
            self.add(result)
        if self.round != int(last):
            raise ValueError("Missing rounds in stats.csv")


class RoundLog(BaseCallback):
    def __init__(self, folder, file, mode, arenas):
        super().__init__()
        self.mode = mode
        self.checkpoint = folder / "blue_latest.zip"
        self.file = file
        self.writer = csv.writer(file)
        self.scores = Scores()
        self.scores.read(file, SHAPED if mode == "shaped" else RESULTS)
        self.first_round = self.last_save = self.scores.round
        self.started = monotonic()
        self.last_end = [self.started] * arenas

    def save(self):
        save_blue(self.model, self.scores.round, self.checkpoint)
        self.last_save = self.scores.round

    def check_stage(self, result, opponent):
        model = self.model
        stage = model.sumo_stage
        # Other arenas can finish the previous stage a few steps later.
        if stage == 2 or opponent != self.stages[stage]:
            return
        model.sumo_stage_rounds += 1
        model.sumo_stage_wins += int(result == "win")
        if model.sumo_stage_rounds == 100:
            if model.sumo_stage_wins >= 70:
                model.sumo_stage += 1
                self.training_env.set_attr("opponent_stage", model.sumo_stage)
                print(f"Red stage: {self.stages[model.sumo_stage]}", flush=True)
            model.sumo_stage_rounds = 0
            model.sumo_stage_wins = 0

    def movement_stats(self, index, info):
        scores = self.scores
        now = monotonic()
        elapsed = now - self.last_end[index]
        self.last_end[index] = now
        pace = 60 * (scores.round - self.first_round) / (now - self.started)
        rates = [round(100 * count / scores.round, 2) for count in scores.counts.values()]
        recent = round(100 * scores.recent.count("win") / len(scores.recent), 2)
        details = [round(info[key], 5) for key in EXTRAS]
        return [*rates, recent, round(elapsed, 3), round(pace, 2), info["red_opponent"],
                *details, index + 1]

    def _on_step(self):
        scores = self.scores
        # Blue and Red share a match, so count only Blue's result.
        stride = 2 if self.mode == "selfplay" else 1
        for i in range(0, len(self.locals["dones"]), stride):
            if not self.locals["dones"][i]:
                continue
            info = self.locals["infos"][i]
            result = info["result"]
            opponent = "selfplay" if stride == 2 else info["red_opponent"]
            scores.add(result)
            if self.mode == "shaped":
                row = self.movement_stats(i, info)
            else:
                row = [scores.ratio(), opponent, i // stride + 1,
                       info["episode"]["r"], self.num_timesteps]
            self.writer.writerow([scores.round, result, *scores.counts.values(), *row])
            self.file.flush()
            scores.show(result, ROUND_LIMIT)
            if self.mode != "selfplay":
                self.check_stage(result, opponent)
            if scores.round >= ROUND_LIMIT:
                return False
        return True

    def _on_rollout_start(self):
        if self.scores.round - self.last_save >= 100:
            self.save()


class TrainingEarlyStopping(EarlyStopping):
    def __init__(self, round_log, patience, min_delta):
        super().__init__(patience, min_delta, min_episodes=100)
        self.round_log = round_log
        self.stage = None
        self.stopped = False

    def restart_stage(self):
        self.stage = self.model.sumo_stage
        self.best_reward = float("-inf")
        self.best_step = self.num_timesteps
        self.last_check = self.num_timesteps

    def _on_training_start(self):
        self.stopped = False
        self.num_timesteps = self.model.num_timesteps
        state = getattr(self.model, "sumo_early_stop", {})
        self.restart_stage()
        if state.get("stage") == self.stage:
            best = state.get("best_reward")
            self.best_reward = float("-inf") if best is None else best
            self.best_step = state["best_step"]
            self.last_check = state["last_check"]

    def get_episodes(self):
        opponent = self.round_log.stages[self.stage]
        return [episode for episode in self.model.ep_info_buffer
                if episode.get("red_opponent") == opponent]

    def _on_step(self):
        # Don't mix results from two Red speeds.
        if self.stage != self.model.sumo_stage:
            self.restart_stage()
        previous_best = self.best_reward
        keep_training = super()._on_step()
        self.model.sumo_early_stop = {
            "stage": self.stage,
            "best_reward": None if self.best_reward == float("-inf") else self.best_reward,
            "best_step": self.best_step,
            "last_check": self.last_check,
        }
        if self.best_reward > previous_best:
            folder = self.round_log.checkpoint.parent
            best_path = folder / f"blue_best_{self.round_log.stages[self.stage]}.zip"
            save_blue(self.model, self.round_log.scores.round, best_path)
        self.stopped = not keep_training
        return keep_training
