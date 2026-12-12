import os
import shutil
import socket
import subprocess
from contextlib import contextmanager, redirect_stdout
from functools import cache
from pathlib import Path

from godot_rl.core.godot_env import GodotEnv


ROOT = Path(__file__).resolve().parent
PROJECT = ROOT / "godot-project"
RUNS = Path(os.environ.get("SUMO_RUNS", ROOT)).expanduser().resolve()
RECORDINGS = RUNS / "recordings"


@cache
def godot():
    binary = os.environ.get("GODOT_BIN")
    if binary:
        binary = os.path.expanduser(binary)
    else:
        for folder in (RUNS, ROOT):
            local = folder / "godot" / "godot"
            if local.is_file():
                binary = str(local)
                break
    if not binary:
        binary = shutil.which("godot") or shutil.which("godot4")
    if not binary:
        raise FileNotFoundError("Set GODOT_BIN to the Godot 4.7.2 executable")

    cache_dir = PROJECT / ".godot"
    if not all((cache_dir / name).is_file() for name in ("global_script_class_cache.cfg", "uid_cache.bin")):
        print("Importing the Godot project...", flush=True)
        result = subprocess.run([binary, "--headless", "--path", str(PROJECT), "--import"],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if result.returncode or not (cache_dir / "uid_cache.bin").is_file():
            raise RuntimeError(f"Godot couldn't import the project.\n{result.stdout[-2500:]}")
    return binary


class Connection(GodotEnv):
    def step_recv(self):
        # godot-rl drops info here. That's where the winner is.
        msg = self._get_json_dict()
        return self._process_obs(msg["obs"]), msg["reward"], msg["done"], msg["info"]


@contextmanager
def open_ring(scene, seed, arena, count, speedup, watch, folder):
    if not (PROJECT / scene / "arena.tscn").is_file():
        raise FileNotFoundError(f"Missing godot-project/{scene}/arena.tscn")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    display = ["--headless"]
    if watch:
        size = "640x400" if count > 1 else "1152x720"
        if scene == "winloss_selfplay":
            size = "960x600"
        display = ["--windowed", "--rendering-method", "gl_compatibility",
                   "--resolution", size, "--audio-driver", "Dummy"]

    cmd = [godot(), *display, "--path", str(PROJECT), f"res://{scene}/arena.tscn",
           f"--port={port}", f"--env_seed={seed}", f"--speedup={speedup}"]
    env = os.environ.copy()
    env.update(SUMO_SEED=str(seed), SUMO_ARENA=str(arena), SUMO_WINDOWS=str(count if watch else 1))
    name = f"console-arena-{arena}.log"
    if arena == 1 and scene != "winloss_selfplay":
        name = "console.log"

    with (folder / name).open("a", buffering=1) as log:
        print(f"Opening {scene} at {speedup:g}x, seed {seed}, watch={watch}", file=log)
        with subprocess.Popen(cmd, env=env, stdout=log, stderr=subprocess.STDOUT,
                              start_new_session=os.name == "posix") as game:
            try:
                with redirect_stdout(log):
                    ring = Connection(port=port)
                try:
                    yield ring
                finally:
                    if game.poll() is None:
                        with redirect_stdout(log):
                            ring.close()
            finally:
                if game.poll() is None:
                    game.terminate()
