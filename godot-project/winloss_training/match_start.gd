extends "res://system/simulation_manager.gd"

var match_seed := OS.get_environment("SUMO_SEED").to_int()
var arena_number := maxi(1, OS.get_environment("SUMO_ARENA").to_int())
var window_count := maxi(1, OS.get_environment("SUMO_WINDOWS").to_int())
var match_index := 0

func place_window() -> void:
	var win := get_window()
	win.title = "Blue - Arena %d" % arena_number
	if window_count == 1:
		return
	var desktop := DisplayServer.screen_get_usable_rect(win.current_screen)
	var columns := ceili(sqrt(float(window_count)))
	var rows := ceili(float(window_count) / columns)
	var cell := Vector2i(floori(float(desktop.size.x) / columns), floori(float(desktop.size.y) / rows))
	var slot := Vector2i((arena_number - 1) % columns, floori(float(arena_number - 1) / columns))
	var frame := win.get_size_with_decorations() - win.size
	var title_offset := win.position - win.get_position_with_decorations()
	win.size = (cell - frame - Vector2i(8, 8)).max(Vector2i.ONE)
	win.position = desktop.position + slot * cell + title_offset + Vector2i(4, 4)

func pick_start() -> void:
	seed((match_seed << 32) + match_index)
	get_node("../RedAgent").change_in = 0.0

func start_simulation() -> void:
	if match_index == 0:
		place_window.call_deferred()
	pick_start()
	match_index += 1
	super.start_simulation()
