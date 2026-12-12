extends "res://winloss_training/match_start.gd"

var swapped := false
var seed_pair := 0

func place_window() -> void:
	super.place_window()
	get_window().title = "Blue vs Blue - Arena %d" % arena_number

func pick_start() -> void:
	# Swap sides on the second match with this seed.
	seed_pair = match_seed + (match_index >> 1)
	seed(seed_pair)
	swapped = match_index % 2 == 1

func start_simulation() -> void:
	super.start_simulation()
	var blue: Robot = get_node("../Robots/BlueRobot")
	var red: Robot = get_node("../Robots/RedRobot")
	if swapped:
		var blue_start := blue.global_position
		blue.teleport(red.global_position)
		red.teleport(blue_start)
		blue.look_at(Vector3.ZERO)
		red.look_at(Vector3.ZERO)
	for bot: Robot in [blue, red]:
		bot.set_drive(0.0, 0.0)
		for body: RigidBody3D in [bot.chassis, bot.left_wheel, bot.right_wheel]:
			body.linear_velocity = Vector3.ZERO
			body.angular_velocity = Vector3.ZERO
