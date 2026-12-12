"""Carry a 13-input Blue over to the new sensors."""

import torch


def add_motion_inputs(model, env):
    weights = model.policy.state_dict()
    optimizer = model.policy.optimizer.state_dict()
    names = {id(parameter): name for name, parameter in model.policy.named_parameters()}
    groups = [[names[id(parameter)] for parameter in group["params"]]
              for group in model.policy.optimizer.param_groups]

    gain = torch.ones(13, device=model.device)
    env.set_attr("scaled_inputs", True)
    if not getattr(model, "sumo_scaled_inputs", False):
        # Old Blue saw raw numbers. Undo the scaling in the first layer.
        env.reset()
        gain = torch.as_tensor(env.get_attr("match")[0].input_scale[:13],
                               dtype=torch.float32, device=model.device)

    model.observation_space = env.observation_space
    model.set_env(env)
    model._setup_model()
    expanded = model.policy.state_dict()
    changed = set()

    for name, after in expanded.items():
        before = weights[name]
        if before.shape == after.shape:
            expanded[name] = before
        elif (before.ndim == after.ndim == 2 and before.shape[0] == after.shape[0]
              and before.shape[1] == 13 and after.shape[1] == 21):
            # Zero weights keep the old policy's first move unchanged.
            after.zero_()
            after[:, :13] = before * gain
            changed.add(name)
        else:
            raise ValueError(f"Can't convert layer {name}")
    model.policy.load_state_dict(expanded)

    for group, group_names in zip(optimizer["param_groups"], groups):
        for parameter, name in zip(group["params"], group_names):
            if name not in changed:
                continue
            state = optimizer["state"].get(parameter, {})
            for key, value in list(state.items()):
                if not torch.is_tensor(value) or value.shape != weights[name].shape:
                    continue
                converted = torch.zeros_like(expanded[name])
                divisor = gain.square() if key in {"exp_avg_sq", "max_exp_avg_sq"} else gain
                converted[:, :13] = value / divisor
                state[key] = converted
    model.policy.optimizer.load_state_dict(optimizer)
    model.sumo_scaled_inputs = True
