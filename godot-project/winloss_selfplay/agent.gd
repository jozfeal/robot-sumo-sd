extends "res://winloss_training/blue_training.gd"

@onready var player := 0 if robot.name == "BlueRobot" else 1

var end_info := {}

func get_obs() -> Dictionary:
	var obs := super.get_obs()
	obs["player"] = [player]
	return obs

func get_obs_space() -> Dictionary:
	var spaces := super.get_obs_space()
	spaces["player"] = {"size": [1], "space": "box"}
	return spaces

func finish(result: String) -> void:
	if not round_result.is_empty():
		return
	super.finish(result)
	var starts = get_node("../SimulationManager")
	end_info = {"result": result, "player": player,
		"match": starts.match_index, "swapped": starts.swapped,
		"seed_pair": starts.seed_pair, "final_observation": final_observation}

func get_info() -> Dictionary:
	return end_info

func set_done_false():
	super.set_done_false()
	end_info = {}
