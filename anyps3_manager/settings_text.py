"""How the settings are presented: names, help and what a player sees first.

Keys, types, defaults, limits and runtime variables stay in settings.FIELDS; this
module only changes what the published schema says about them. A setting that is
not listed as advanced here or in FIELDS is shown to everybody, so keep that list
to things a player understands and may want to change.
"""

# Section order, with the heading shown for each group name.
GROUPS = {"Video": "Picture", "Audio": "Sound", "Input": "Controller", "Saves": "Saved games", "General": "General",
          "Performance": "Performance", "Build": "Building games", "Diagnostics": "Diagnostics", "Experimental": "Experimental"}


# The offered resolutions: ANYPS3_RENDER_SCALE value -> name. The runtime multiplies
# the game's own picture (720p for the supported game) and accepts exactly these
# values. This is the one list to extend, together with the runtime's own table
# (graphics_render_scales in anyps3/rsx_vk_graphics.py).
RESOLUTIONS = {1: "Native (720p)", 1.5: "1080p", 2: "1440p", 3: "4K (2160p)", 4: "2880p"}


def text(label, description, **extra):
    return dict(label=label, description=description, **extra)


TEXT = {
    "video.render_scale": text("Resolution", "Higher resolutions are sharper but need a faster graphics card; 4K and 2880p are very demanding. "
                               "Used the next time you play. The names apply to games that draw at 720p, such as Ratchet & Clank: A Crack in Time.",
                               choice_labels={str(scale): name for scale, name in RESOLUTIONS.items()}),
    "video.present_mode": text("Screen synchronisation", "How finished frames reach the screen. Keep V-Sync unless controls feel delayed.",
                               choice_labels={"fifo": "V-Sync (no tearing)", "mailbox": "Low latency (no tearing)", "immediate": "Off (may tear)"}),
    "video.window_mode": text("Window mode", "How the game window opens.",
                              choice_labels={"windowed": "Window", "fullscreen": "Full screen", "borderless": "Borderless window"}),
    "video.width": text("Window width", "Initial width of the game window.", unit="px"),
    "video.height": text("Window height", "Initial height of the game window.", unit="px"),
    "video.fast_render_scale": text("Fast rendering above native resolution", "Renders only the higher resolution instead of both it and the native one. "
                                    "Turn off if a scaled game shows wrong images. No effect at the native resolution."),
    "audio.enabled": text("Enable game audio", "Turn off to play silently."),
    "input.rumble": text("Controller vibration", "Lets the game use vibration on controllers that support it."),
    "input.skip_intro": text("Skip intro", "Presses START for you through the notices, logos and title screen until the main menu appears. "
                             "It stops there, after 3 minutes, or as soon as you press a button."),
    "input.sdl_mappings": text("Custom SDL button mappings", "Extra lines in the SDL GameController database format, for controllers that SDL does not know.", advanced=True),
    "input.ps5_hidapi": text("Direct DualSense support", "Uses SDL's own DualSense driver, which provides motion sensors and vibration.", advanced=True),
    "input.pad_config": text("Port assignment and mapping", "Controller configuration in JSON form."),
    "saves.backup_before_run": text("Back up saved games before playing", "Makes a copy every time you press Play."),
    "saves.keep": text("Automatic backups to keep", "Older automatic backups are deleted. Backups you make yourself are always kept."),
    "saves.backup_game_data": text("Include installed game data in backups", "Also copies data the game installed on the virtual hard disk. Backups can become large.", advanced=True),
    "user.name": text("Player name", "The PS3 user name for newly imported games. Existing saved games keep theirs."),
    "firmware.id": text("Firmware version", "Identifier of a firmware in the library. Empty uses the one the game was imported with. Changing it requires a rebuild.", advanced=True),
    "run.stop_timeout": text("Wait before forcing the game to close", "After Stop, the game gets this long to exit on its own.", unit="s", advanced=True),
    "run.keep": text("Play sessions to keep", "Logs and results of older sessions are deleted.", advanced=True),
    "run.memory_max": text("Memory limit for a game", "The game is closed if it needs more. For example 24G or 8000M.", advanced=True),
    "run.cpus": text("Processor use", "Which processor cores a game may use. AnyPS3 decides this for the PC it runs on.", automatic="Automatic (recommended)",
                     manual_help="To choose yourself, enter a list such as 0-5,12-17. A list can switch the automatic split off. Clear it to return to automatic."),
    "performance.rsx_threads": text("Graphics helper threads", "0 lets the runtime decide."),
    "performance.rsx_memory_cache_mb": text("Graphics memory cache", "Upper limit for the RSX memory cache.", unit="MiB"),
    "performance.timer_slack_ns": text("Timer slack", "How far Linux may delay the game's timers.", unit="ns"),
    "build.jobs": text("Parallel compiler jobs", "More is faster but needs more memory.", advanced=True),
    "build.compile_memory_max": text("Memory limit for compiling", "A build that needs more is stopped. For example 24G.", advanced=True),
    "build.translate_memory_max": text("Memory limit for translating", "Limit for the step before compiling. For example 12G.", advanced=True),
    "build.cpus": text("Processors for building", "For example 6-11,18-23. Empty allows all.", advanced=True),
    "build.extra_flags": text("Extra C++ compiler flags", "The default optimises for this PC and keeps floating-point results exact. Changing it requires a rebuild.", advanced=True),
    "build.keep_intermediates": text("Keep generated source and object files", "Useful for debugging; needs several GB per build.", advanced=True),
    "build.object_cache_gib": text("Compiler cache size", "Makes rebuilds after an update much faster. Oldest files are deleted first.", unit="GiB", advanced=True),
    "diagnostics.perf_report": text("Record frame rate", "Writes frame rate reports to the session log. Needed for the average FPS in Play history."),
    "diagnostics.pad_trace": text("Log controller input", "Writes every reported controller state to the session log."),
    "diagnostics.vulkan_validation": text("Vulkan validation", "Checks every graphics call. Very slow; needs the Khronos validation layer."),
    "diagnostics.capture_stride": text("Save every Nth frame as a picture", "0 turns this off."),
    "diagnostics.spu_max_steps": text("SPU instruction budget", "A thread that exceeds this many instructions stops the game."),
    "diagnostics.sleep_budget_us": text("Total sleep budget", "The game stops when it has slept longer than this in total.", unit="µs"),
    "experimental.recorder": text("Asynchronous draw recorder", "Records draws in the background, which is faster. Turn off if a game shows wrong colours."),
}


def present(schema):
    """The schema in display order, with this module's text merged in."""
    order = list(GROUPS)
    result = {key: dict(spec, **TEXT.get(key, {}), group_label=GROUPS.get(spec["group"], spec["group"])) for key, spec in schema.items()}
    position = {key: i for i, key in enumerate(TEXT)}
    return dict(sorted(result.items(), key=lambda item: (order.index(item[1]["group"]) if item[1]["group"] in order else len(order),
                                                         position.get(item[0], len(position)))))
