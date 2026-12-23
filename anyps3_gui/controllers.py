"""Connected controllers and a live input test; SDL itself runs in the manager."""

import json

from PySide6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QPlainTextEdit, QVBoxLayout

from .widgets import Table, button, label

BUTTONS = ("Cross", "Circle", "Square", "Triangle", "Select", "PS", "Start", "L3", "R3", "L1", "R1",
           "Up", "Down", "Left", "Right", "Mute/Share", "Paddle 1", "Paddle 2", "Paddle 3", "Paddle 4", "Touchpad")
BATTERY = {-1: "Unknown", 0: "Empty", 1: "Low", 2: "Medium", 3: "Full", 4: "Cable"}


def yes(key):
    return lambda record: "Yes" if record.get(key) else "No"


def describe(pad):
    """Live state in words, with the PS3 names of the buttons."""
    pressed = [BUTTONS[i] if i < len(BUTTONS) else f"Button {i}" for i, down in enumerate(pad.get("buttons", [])) if down]
    axes = [round(100*value/32767) for value in pad.get("axes", [])]
    lines = [pad.get("name", "Controller"), "  Pressed: " + (", ".join(pressed) or "nothing")]
    if len(axes) >= 6:
        lines += [f"  Left stick: {axes[0]:+d} %, {axes[1]:+d} %     Right stick: {axes[2]:+d} %, {axes[3]:+d} %",
                  f"  L2: {axes[4]} %     R2: {axes[5]} %"]
    return "\n".join(lines)


class Controllers(QDialog):
    def __init__(self, client, parent=None):
        super().__init__(parent)
        self.client = client
        self.monitor = None
        self.pads = []
        self.setWindowTitle("Controllers")
        self.resize(820, 520)
        layout = QVBoxLayout(self)
        label("Connect a controller by cable or Bluetooth; the first one plays as player 1. Xbox-style controllers and the "
              "DualSense are supported with their standard layout.", None, layout)
        self.table = Table([("name", "Controller"), ("battery", "Battery", lambda r: BATTERY.get(r.get("battery"), r.get("battery"))),
                            ("rumble", "Vibration", yes("rumble")), ("motion", "Motion sensors", yes("motion")),
                            ("serial", "Serial"), ("guid", "SDL GUID")],
                           empty="No controller found. Connect one, then choose Refresh.")
        self.table.setMinimumHeight(110)
        layout.addWidget(self.table, 1)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.monitor_button = button("Test buttons and sticks", self.start_monitor, actions)
        self.stop_button = button("Stop test", self.stop_monitor, actions)
        self.rumble_button = button("Test vibration", self.rumble, actions)
        actions.addStretch()
        button("Refresh", self.refresh, actions)
        self.live = QPlainTextEdit()
        self.live.setReadOnly(True)
        self.live.setPlaceholderText("Start the test, then press buttons on the controller.")
        layout.addWidget(self.live, 1)
        self.raw = QCheckBox("Show raw data")
        self.raw.toggled.connect(self.show_live)
        layout.addWidget(self.raw)
        label("This test shows what the PC receives, not what the game does with it. Vibration in games can be turned off in "
              "Settings → Controller. Changing the button layout is not possible yet.", "muted", layout)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.close)
        layout.addWidget(close)
        self.table.itemSelectionChanged.connect(self.update_actions)
        self.update_actions()
        self.refresh()

    def refresh(self):
        self.client.call(["pads", "list"], self.listed)

    def listed(self, result):
        self.table.fill(result["pads"])
        if self.table.selected() is None and result["pads"]:
            self.table.selectRow(0)

    def update_actions(self):
        testing = self.monitor is not None
        self.monitor_button.setVisible(not testing)
        self.monitor_button.setEnabled(not testing and bool(self.table.records))
        self.stop_button.setVisible(testing)
        self.stop_button.setEnabled(testing)
        selected = self.table.selected()
        supported = bool(selected and selected.get("rumble"))
        self.rumble_button.setEnabled(supported)
        self.rumble_button.setToolTip("Vibrates the selected controller briefly." if supported else
                                      "Select a controller first." if not selected else "This controller has no vibration.")

    def monitor_done(self):
        self.monitor = None
        self.update_actions()

    def start_monitor(self):
        if self.monitor:
            return
        self.monitor = self.client.call(["pads", "monitor"], event=self.input)
        self.monitor.done.connect(self.monitor_done)
        self.update_actions()

    def input(self, data):
        self.pads = data.get("pads", [])
        self.table.fill([{k: v for k, v in pad.items() if k not in ("axes", "buttons")} for pad in self.pads])
        self.show_live()

    def show_live(self):
        if self.pads or self.monitor:
            self.live.setPlainText(json.dumps(self.pads, indent=2) if self.raw.isChecked() else
                                   "\n\n".join(map(describe, self.pads)) or "No controller connected.")

    def stop_monitor(self):
        if self.monitor:
            # Ending the test on purpose is not a manager failure.
            self.monitor.closing = True
            self.monitor.process.terminate()

    def rumble(self):
        if record := self.table.selected():
            self.client.call(["pads", "rumble-test", record["id"]])

    def done(self, result):
        # Close, Escape and the window button all end here.
        self.stop_monitor()
        super().done(result)
