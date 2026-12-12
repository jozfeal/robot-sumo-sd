extends Node3D

@export var controller: RobotController
@export var target_robot: Robot

var change_in := 0.0
var pace: float = 0.65
var aim_offset: float = 0.0

func _physics_process(delta: float) -> void:
	change_in -= delta
	if change_in <= 0.0:
		change_in = randf_range(0.35, 0.85)
		pace = randf_range(0.45, 0.78)
		if randf() < 0.12:
			pace *= 0.35
		aim_offset = randf_range(-0.09, 0.09)

	var pose := controller.robot.get_visual_transform()
	var to_blue := target_robot.get_visual_transform().origin - pose.origin
	to_blue.y = 0.0
	var local_target := pose.basis.orthonormalized().inverse() * to_blue
	var angle := wrapf(atan2(local_target.x, -local_target.z) + aim_offset, -PI, PI)
	var turn := clampf(0.75 * angle, -0.65, 0.65)
	var drive := pace * maxf(0.0, cos(angle))
	# Forward is negative on both wheels.
	controller.receive_input(Vector2(-drive - turn, -drive + turn))
