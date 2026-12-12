extends "res://winloss_training/blue_training.gd"

@export var start_red_still := true
@onready var red: Robot = get_node("../Robots/RedRobot")
@onready var red_speed: float = red.max_wheel_speed

func _ready() -> void:
	super._ready()
	if start_red_still:
		red.max_wheel_speed = 0.0

func get_action_space() -> Dictionary:
	var actions := super.get_action_space()
	actions["red_mode"] = {"size": 3, "action_type": "discrete"}
	return actions

func set_action(action) -> void:
	super.set_action(action)
	red.max_wheel_speed = red_speed * [1.0, 0.5, 0.0][int(action["red_mode"])]

func get_obs() -> Dictionary:
	var obs := super.get_obs()
	var pose := red.get_visual_transform()
	var offset := robot.get_visual_transform().origin - pose.origin
	var local := pose.basis.orthonormalized().inverse() * offset / (2.0 * radius)
	obs["red_target"] = [clampf(local.x, -1.0, 1.0), clampf(-local.z, -1.0, 1.0)]
	return obs

func get_obs_space() -> Dictionary:
	var spaces := super.get_obs_space()
	spaces["red_target"] = {"size": [2], "space": "box"}
	return spaces

func get_info() -> Dictionary:
	var info := super.get_info()
	if not round_result.is_empty():
		var other: String = {"win": "loss", "loss": "win", "draw": "draw"}[round_result]
		info["red_result"] = other
		info["red_reward"] = points(other)
	return info
