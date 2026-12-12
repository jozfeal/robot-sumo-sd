extends "res://winloss_training/outcome_reward.gd"

const OUTCOME_POINTS := {"win": 2, "loss": -2.0, "draw": -1}

const FIRST_FRONT_HIT := 0.25
const APPROACH_PER_UNIT := 0.10
const MAX_APPROACH := 1.0
const PUSH_PER_UNIT := 0.75
const MAX_PUSH := 3.0
const PUSH_OVERLAP := 0.30
const TURN_PROGRESS := 0.30
const MAX_CIRCLE_COST := 1.0
const SELF_EXIT_COST := 0.50
const MOVED := 0.00001
const AIM_PROGRESS := 0.15

@onready var blue: Robot = controller.robot
@onready var center := Vector2(ring.global_position.x, ring.global_position.z)
@onready var blue_parts := [blue.chassis, blue.left_wheel, blue.right_wheel]
@onready var red_parts := [red.chassis, red.left_wheel, red.right_wheel]
@onready var scoop: CollisionShape3D = blue.chassis.get_node("ScoopCollisionShape")

var tracking := false
var last_blue := Vector2.ZERO
var last_red := Vector2.ZERO
var scoop_index := -1
var scoop_contacts := {}
var front_hit := false
var approach_distance := 0.0
var approach_total := 0.0
var pushing_red := false
var net_push := 0.0
var push_total := 0.0
var aim_total := 0.0

var best_gap := INF
var best_push := 0.0
var last_heading := Vector2.ZERO
var turn_angle := 0.0
var progress_made := 0.0
var quarter_turns := 0
var empty_quarters := 0
var empty_turns := 0
var circle_cost := 0.0

var time_since_hit := INF
var time_since_drive := INF
var rim_drive := 0.0
var rim_contested := false
var self_exit := false

func _ready() -> void:
	super._ready()
	for part: RigidBody3D in blue_parts:
		part.max_contacts_reported = maxi(32, part.max_contacts_reported)
		part.contact_monitor = true
	for owner_id in blue.chassis.get_shape_owners():
		if blue.chassis.shape_owner_get_owner(owner_id) == scoop:
			scoop_index = blue.chassis.shape_owner_get_shape_index(owner_id, 0)
			break
	assert(scoop_index >= 0, "Missing front scoop")
	blue.chassis.body_shape_entered.connect(track_scoop_contact.bind(true))
	blue.chassis.body_shape_exited.connect(track_scoop_contact.bind(false))

func position_xz(bot: Robot) -> Vector2:
	var pos := bot.get_visual_transform().origin
	return Vector2(pos.x, pos.z)

func touching_red() -> bool:
	for part: RigidBody3D in blue_parts:
		for other in part.get_colliding_bodies():
			if other in red_parts:
				return true
	return false

func track_scoop_contact(_rid: RID, body: Node, other_shape: int, local_shape: int, entered: bool) -> void:
	if local_shape != scoop_index or body not in red_parts:
		return
	var pair := Vector2i(red_parts.find(body), other_shape)
	if entered:
		scoop_contacts[pair] = true
	else:
		scoop_contacts.erase(pair)

func points(result: String) -> float:
	return OUTCOME_POINTS[result]

func set_action(action) -> void:
	super.set_action(action)
	if not tracking and round_result.is_empty():
		last_blue = position_xz(blue)
		last_red = position_xz(red)
		best_gap = last_blue.distance_to(last_red)
		last_heading = blue_heading()
		tracking = true

func blue_heading() -> Vector2:
	var nose := -blue.get_visual_transform().basis.z
	return Vector2(nose.x, nose.z).normalized()

func _physics_process(delta: float) -> void:
	super._physics_process(delta)
	if tracking and round_result.is_empty():
		var front := not scoop_contacts.is_empty()
		track_motion(blue_heading(), front, front or touching_red(), delta)

func restart_turn(heading: Vector2) -> void:
	last_heading = heading
	turn_angle = 0.0
	quarter_turns = 0
	progress_made = 0.0

func track_turn(heading: Vector2, powered: bool, progress: float) -> void:
	progress_made += progress
	if last_heading == Vector2.ZERO or heading == Vector2.ZERO or progress_made >= TURN_PROGRESS:
		restart_turn(heading)
		return
	var turn := last_heading.angle_to(heading)
	last_heading = heading
	if not powered:
		return
	turn_angle += turn
	# Allow half a turn before charging for extra rotation.
	while absf(turn_angle) + 0.000001 >= PI / 2.0:
		var direction := int(signf(turn_angle))
		turn_angle -= direction * PI / 2.0
		if direction * quarter_turns < 0:
			quarter_turns = 0
		quarter_turns += direction
		if absi(quarter_turns) % 4 == 0:
			empty_turns += 1
		if absi(quarter_turns) > 2:
			empty_quarters += 1
			var cost := MAX_CIRCLE_COST * empty_quarters / (8.0 + empty_quarters)
			pending_reward -= cost - circle_cost
			circle_cost = cost

func track_rim(blue_pos: Vector2, drive_direction: Vector2, driven_distance: float, touch: bool, delta: float) -> void:
	var radial_distance := blue_pos.distance_to(center)
	time_since_hit = 0.0 if touch else time_since_hit + delta
	time_since_drive += delta
	if radial_distance < 0.78 * radius:
		rim_contested = false
		rim_drive = 0.0
		return
	if touch:
		rim_contested = true
		rim_drive = 0.0
		return
	var outward := radial_distance - last_blue.distance_to(center)
	var powered_out := driven_distance * maxf(0.0, drive_direction.dot(center.direction_to(blue_pos)))
	if outward > MOVED and powered_out > MOVED:
		if time_since_drive > 0.5:
			rim_drive = 0.0
		time_since_drive = 0.0
		rim_drive += minf(outward, powered_out)
	elif outward < 0.0:
		rim_drive = maxf(0.0, rim_drive + outward)

func drove_out() -> bool:
	return (tracking and not rim_contested and time_since_hit >= 0.8
		and time_since_drive <= 0.5 and rim_drive >= 0.20
		and last_blue.distance_to(center) >= 0.90 * radius)

func red_driving_outward(outward: Vector2) -> bool:
	var red_nose: Vector3 = -red.get_visual_transform().basis.z
	var red_heading := Vector2(red_nose.x, red_nose.z).normalized()
	var red_motor := 0.5 * (red.get_left_wheel_speed() + red.get_right_wheel_speed())
	return red_motor * red_heading.dot(outward) > 0.0

func track_aim(nose: Vector2, to_red: Vector2) -> void:
	var aim := nose.dot(to_red)
	var old_nose := last_heading if last_heading != Vector2.ZERO else nose
	var turn_gain := aim - old_nose.dot(to_red)
	var aim_credit := clampf(aim_total + AIM_PROGRESS * turn_gain, -0.30, 0.30)
	pending_reward += aim_credit - aim_total
	aim_total = aim_credit

func track_approach(gap_change: float, driven_distance: float) -> void:
	if driven_distance > MOVED:
		approach_distance += clampf(gap_change, -driven_distance, driven_distance)
		var credit := clampf(APPROACH_PER_UNIT * approach_distance, -MAX_APPROACH, MAX_APPROACH)
		pending_reward += credit - approach_total
		approach_total = credit

func track_push(blue_pos: Vector2, red_pos: Vector2, nose: Vector2,
		front_push: bool, driving: bool, touch: bool) -> void:
	var blue_step := blue_pos - last_blue
	var red_step := red_pos - last_red
	var red_out := red_pos.distance_to(center) - last_red.distance_to(center)
	if front_push:
		pushing_red = true
		if not front_hit:
			front_hit = true
			pending_reward += FIRST_FRONT_HIT
	if not touch or not driving or (red_pos - blue_pos).dot(nose) < -PUSH_OVERLAP:
		pushing_red = false
	var shove := 0.0
	if pushing_red and red_out > 0.0:
		var outward := center.direction_to(red_pos)
		# Red driving itself out doesn't count as a shove.
		if red_driving_outward(outward):
			pushing_red = false
		else:
			var shared_forward := minf(blue_step.dot(nose), red_step.dot(nose))
			var driven_out := maxf(0.0, shared_forward) * maxf(0.0, nose.dot(outward))
			shove = clampf(minf(blue_step.dot(outward), driven_out), 0.0, red_out)
	net_push = maxf(0.0, net_push + minf(red_out, 0.0) + shove)
	# no double dipping on the same push
	var earned := minf(MAX_PUSH, PUSH_PER_UNIT * net_push)
	if earned > push_total:
		pending_reward += earned - push_total
		push_total = earned

func track_motion(nose: Vector2, front: bool, touch: bool, delta: float) -> void:
	var blue_pos := position_xz(blue)
	var red_pos := position_xz(red)
	var blue_step := blue_pos - last_blue
	var red_step := red_pos - last_red
	var to_red := last_blue.direction_to(last_red)
	track_aim(nose, to_red)

	var throttle := -0.5 * (input_value.x + input_value.y)
	var drive_direction := signf(throttle) * nose
	var driven_distance := maxf(0.0, blue_step.dot(drive_direction))
	# Red coming to us doesn't count. Use its old spot.
	var gap_change := last_blue.distance_to(last_red) - blue_pos.distance_to(last_red)
	if not touch:
		track_approach(gap_change, driven_distance)

	var advance := blue_step.dot(to_red)
	var front_push := (front and throttle > 0.0 and driven_distance > MOVED
		and nose.dot(to_red) > 0.25 and advance > MOVED)
	track_push(blue_pos, red_pos, nose, front_push, throttle > 0.0, touch)

	var gap := blue_pos.distance_to(red_pos)
	var progress := clampf(best_gap - gap, 0.0, minf(driven_distance, maxf(0.0, gap_change)))
	best_gap = minf(best_gap, gap)
	var push_progress := maxf(0.0, net_push - best_push)
	best_push = maxf(best_push, net_push)
	var pushed_back := (touch and -advance > maxf(MOVED, 0.5 * blue_step.length())
		and red_step.dot(-to_red) > maxf(MOVED, 0.5 * red_step.length()))
	var powered := not is_equal_approx(input_value.x, input_value.y) or driven_distance > MOVED
	track_turn(nose, powered and not pushed_back, progress + push_progress)
	track_rim(blue_pos, drive_direction, driven_distance, touch, delta)
	last_blue = blue_pos
	last_red = red_pos

func finish(result: String) -> void:
	if not round_result.is_empty():
		return
	super.finish(result)
	if result == "loss" and drove_out() and scoop_contacts.is_empty() and not touching_red():
		self_exit = true
		pending_reward -= SELF_EXIT_COST

func get_info() -> Dictionary:
	var info := super.get_info()
	if not round_result.is_empty():
		info["empty_turns"] = empty_turns
		info["circle_penalty"] = -circle_cost
		info["front_hit"] = int(front_hit)
		info["push_reward"] = push_total
		info["approach_reward"] = approach_total
		info["self_exit"] = int(self_exit)
		info["self_exit_penalty"] = -SELF_EXIT_COST if self_exit else 0.0
	return info

func clear_progress() -> void:
	tracking = false
	aim_total = 0.0
	scoop_contacts.clear()
	front_hit = false
	approach_distance = 0.0
	approach_total = 0.0
	pushing_red = false
	net_push = 0.0
	best_push = 0.0
	push_total = 0.0
	pending_reward = 0.0
	restart_turn(Vector2.ZERO)
	empty_quarters = 0
	empty_turns = 0
	circle_cost = 0.0
	time_since_hit = INF
	time_since_drive = INF
	rim_drive = 0.0
	rim_contested = false
	self_exit = false

func reset():
	super.reset()
	if round_result.is_empty():
		clear_progress()

func set_done_false():
	if not round_result.is_empty():
		clear_progress()
	super.set_done_false()
