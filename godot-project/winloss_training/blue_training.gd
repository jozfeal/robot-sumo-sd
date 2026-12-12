extends RLAgent

@onready var robot: Robot = controller.robot
@onready var ring: CollisionShape3D = get_node("../RingArea/CollisionShape3D")
@onready var radius: float = (ring.shape as CylinderShape3D).radius * ring.global_transform.basis.x.length()

var round_result := ""
var final_observation := {}
var pending_reward := 0.0

func _ready() -> void:
	super._ready()
	get_node("../RingArea").round_over.connect(_record_ring_exit)
	get_node("../RoundTimer").timeout.connect(finish.bind("draw"))

func get_obs() -> Dictionary:
	feedback = StateFeedback.get_feedback(robot)
	var obs := super.get_obs()
	var own := get_agent_state()
	var other := get_enemy_state()

	# Both speeds go in this bot's frame, even when we're playing Red.
	var basis := robot.get_visual_transform().basis.orthonormalized().inverse()
	var speed: Vector3 = basis * own["linear_velocity"]
	var other_speed: Vector3 = basis * other["linear_velocity"]
	obs["obs"].append_array([
		speed.x, speed.y, speed.z, own["angular_velocity"].y,
		other_speed.x, other_speed.y, other_speed.z, other["angular_velocity"].y
	])
	var width := 2.0 * radius
	var wheel := robot.max_wheel_speed
	obs["obs_scale"] = [
		radius, radius, radius, PI, PI, PI, wheel, wheel, 1.0, 1.0,
		width, width, width, width, width, width, TAU, width, width, width, TAU
	]
	return obs

func get_obs_space() -> Dictionary:
	return {
		"obs": {"size": [21], "space": "box"},
		"obs_scale": {"size": [21], "space": "box"}
	}

func _record_ring_exit() -> void:
	var frame := StateFeedback.get_feedback(robot)
	var winner: int = frame[0]
	if winner == 0:
		finish("draw")
	elif winner > 0:
		finish("win" if frame[winner]["robot"] == robot else "loss")

func points(result: String) -> float:
	return {"win": 1.0, "loss": -1.0, "draw": 0.0}[result]

func finish(result: String) -> void:
	if not round_result.is_empty():
		return
	round_result = result
	final_observation = get_obs()
	pending_reward += points(result)

func get_reward() -> float:
	var earned := pending_reward
	pending_reward = 0.0
	return earned

func get_info() -> Dictionary:
	if round_result.is_empty():
		return {}
	return {"result": round_result, "is_success": round_result == "win",
		"final_observation": final_observation}

func reset():
	super.reset()
	done = false
	input_value = Vector2.ZERO

func get_done():
	return not round_result.is_empty()

func set_done_false():
	# Hang onto the result till Sync's picked it up.
	round_result = ""
	final_observation = {}
	pending_reward = 0.0
