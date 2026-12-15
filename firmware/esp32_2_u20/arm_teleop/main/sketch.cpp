// arm_teleop — SO-100 follower arm over Bluetooth (Xbox controller) on ESP32 #2 (U20), Mango Control Hub Rev F
// Drop this file (and sts_bus.h) into the `main` folder of the esp-idf-arduino-bluepad32-template,
// replacing its sketch.cpp. Build with the esp32-s3-devkit-1 environment.
//
// Controls (see the setup guide):
//   Menu (hold 1 s)  enable: torque on, arm holds where it is
//   B                stop: arm freezes in place (torque stays on)
//   View (hold 2 s)  torque OFF: arm goes limp, SUPPORT IT FIRST
//   Left stick X/Y   shoulder pan / shoulder lift
//   Right stick Y/X  elbow / wrist flex
//   LB / RB          wrist roll
//   LT / RT          gripper close / open
//   Y                glide all joints to centre (2048)
//   D-pad up/down    speed: slow / medium / fast

#include "sdkconfig.h"
#include <Arduino.h>
#include <Bluepad32.h>
#include "sts_bus.h"

// ---------- Joint setup: flip a `dir` to -1 if a joint moves the wrong way ----------
struct Joint { uint8_t id; const char *name; int dir; };
static Joint J[6] = {
    {1, "shoulder_pan", +1},
    {2, "shoulder_lift", +1},
    {3, "elbow_flex", +1},
    {4, "wrist_flex", +1},
    {5, "wrist_roll", +1},
    {6, "gripper", +1},
};

static const float MAX_RATE = 700.0f;    // counts per second at full stick (4096 counts = 360 deg)
static const float SPEEDS[3] = {0.3f, 0.6f, 1.0f};
static const int DEADZONE = 60;          // stick range is about -512..511
static const uint16_t SERVO_SPEED = 2400;
static const uint8_t SERVO_ACC = 40;
static const uint32_t PERIOD_MS = 20;    // 50 Hz servo updates

static const uint8_t DPAD_UP = 0x01, DPAD_DOWN = 0x02;

ControllerPtr myControllers[BP32_MAX_GAMEPADS];

static float target[6];
static int lim[6][2];
static bool enabled = false;     // sticks move the arm
static bool torqueOn = false;
static bool homing = false;
static int speedIdx = 0;
static uint32_t menuSince = 0, viewSince = 0;
static uint8_t lastDpad = 0;
static uint32_t lastTick = 0, lastPrint = 0;

// ---------- Bluepad32 callbacks ----------
void onConnectedController(ControllerPtr ctl) {
  for (int i = 0; i < BP32_MAX_GAMEPADS; i++) {
    if (myControllers[i] == nullptr) {
      myControllers[i] = ctl;
      Console.printf("Controller connected (slot %d): %s\n", i, ctl->getModelName().c_str());
      return;
    }
  }
  Console.println("Controller connected, but no free slot");
}

void onDisconnectedController(ControllerPtr ctl) {
  for (int i = 0; i < BP32_MAX_GAMEPADS; i++) {
    if (myControllers[i] == ctl) { myControllers[i] = nullptr; }
  }
  enabled = false;   // freeze: torque stays on and the arm holds its pose
  homing = false;
  Console.println("Controller disconnected: arm frozen (holding position)");
}

static ControllerPtr activeController() {
  for (auto c : myControllers) if (c && c->isConnected() && c->isGamepad()) return c;
  return nullptr;
}

// ---------- Arm helpers ----------
static float axisNorm(int v) {           // -1..1 with dead zone
  if (abs(v) < DEADZONE) return 0;
  float x = (abs(v) - DEADZONE) / (512.0f - DEADZONE);
  return constrain(v > 0 ? x : -x, -1.0f, 1.0f);
}

static bool readAll() {
  bool ok = true;
  for (int i = 0; i < 6; i++) {
    int p, mn = 0, mx = 4095;
    if (!sts::readPos(J[i].id, p)) { Console.printf("  no reply from ID %d (%s)\n", J[i].id, J[i].name); ok = false; continue; }
    sts::read16(J[i].id, sts::REG_MIN_LIMIT, mn);
    sts::read16(J[i].id, sts::REG_MAX_LIMIT, mx);
    if (mx <= mn) { mn = 0; mx = 4095; }
    lim[i][0] = mn; lim[i][1] = mx;
    target[i] = p;
  }
  return ok;
}

static void enableArm() {
  if (!readAll()) { Console.println("Enable refused: not all 6 servos answered. Run arm_setup `scan`."); return; }
  for (int i = 0; i < 6; i++) {
    sts::write8(J[i].id, sts::REG_ACC, SERVO_ACC);
    sts::torque(J[i].id, true);
  }
  torqueOn = true;
  enabled = true;
  homing = false;
  Console.println("ENABLED: arm live");
}

static void torqueOffAll() {
  for (int i = 0; i < 6; i++) sts::torque(J[i].id, false);
  torqueOn = false;
  enabled = false;
  homing = false;
  Console.println("TORQUE OFF: arm limp");
}

static void sendTargets() {
  uint8_t ids[6];
  int pos[6];
  for (int i = 0; i < 6; i++) { ids[i] = J[i].id; pos[i] = (int)target[i]; }
  sts::syncGoal(ids, pos, 6, SERVO_SPEED);
}

// ---------- Arduino ----------
void setup() {
  Console.printf("Firmware: %s\n", BP32.firmwareVersion());
  BP32.setup(&onConnectedController, &onDisconnectedController, true);
  // To forget old pairings (e.g. after swapping controllers), uncomment, flash once, then comment out again:
  // BP32.forgetBluetoothKeys();
  BP32.enableVirtualDevice(false);
  BP32.enableBLEService(false);

  // Kit servo board on J15: TX GPIO8 (pin 4), RX GPIO9 (pin 3). Swap 8/9 here if `port` in arm_setup found it swapped.
  sts::begin(8, 9, -1, true);
  sts::begin(8, 9, -1, sts::detectEcho());
  delay(200);
  int found = 0;
  for (int i = 0; i < 6; i++) if (sts::ping(J[i].id)) found++;
  Console.printf("SO-100 teleop ready: %d/6 servos answer. Turn the controller on (hold its pair button 3 s the first time).\n", found);
  Console.println("Hold Menu 1 s to enable.");
}

void loop() {
  BP32.update();
  ControllerPtr ctl = activeController();
  uint32_t now = millis();

  if (ctl) {
    // Menu held 1 s -> enable
    if (ctl->miscStart()) { if (!menuSince) menuSince = now; if (now - menuSince > 1000 && !enabled) enableArm(); }
    else menuSince = 0;

    // View held 2 s -> torque off
    if (ctl->miscSelect()) { if (!viewSince) viewSince = now; if (now - viewSince > 2000 && torqueOn) torqueOffAll(); }
    else viewSince = 0;

    // B -> freeze
    if (ctl->b() && enabled) { enabled = false; homing = false; Console.println("STOPPED: holding position (hold Menu 1 s to resume)"); }

    // Y -> glide home
    if (ctl->y() && enabled && !homing) { homing = true; Console.println("Homing to centre ..."); }

    // D-pad speed
    uint8_t d = ctl->dpad();
    if ((d & DPAD_UP) && !(lastDpad & DPAD_UP)) { speedIdx = min(speedIdx + 1, 2); Console.printf("Speed %d/3\n", speedIdx + 1); }
    if ((d & DPAD_DOWN) && !(lastDpad & DPAD_DOWN)) { speedIdx = max(speedIdx - 1, 0); Console.printf("Speed %d/3\n", speedIdx + 1); }
    lastDpad = d;
  }

  if (now - lastTick >= PERIOD_MS) {
    float dt = (now - lastTick) / 1000.0f;
    if (dt > 0.1f) dt = 0.1f;
    lastTick = now;

    if (enabled && ctl) {
      float in[6];
      in[0] = axisNorm(ctl->axisX());                 // shoulder pan
      in[1] = -axisNorm(ctl->axisY());                // shoulder lift (stick up = positive)
      in[2] = -axisNorm(ctl->axisRY());               // elbow
      in[3] = axisNorm(ctl->axisRX());                // wrist flex
      in[4] = (ctl->r1() ? 1.0f : 0.0f) - (ctl->l1() ? 1.0f : 0.0f);           // wrist roll
      in[5] = (ctl->throttle() - ctl->brake()) / 1023.0f;                       // gripper: RT open, LT close

      bool anyInput = false;
      for (int i = 0; i < 6; i++) if (fabsf(in[i]) > 0.01f) anyInput = true;
      if (anyInput && homing) { homing = false; Console.println("Homing cancelled"); }

      float rate = MAX_RATE * SPEEDS[speedIdx];
      for (int i = 0; i < 6; i++) {
        if (homing) {
          float step = MAX_RATE * 0.5f * dt;
          float err = 2048.0f - target[i];
          target[i] += constrain(err, -step, step);
        } else {
          target[i] += J[i].dir * in[i] * rate * dt;
        }
        target[i] = constrain(target[i], (float)lim[i][0], (float)lim[i][1]);
      }
      if (homing) {
        bool done = true;
        for (int i = 0; i < 6; i++) if (fabsf(target[i] - 2048.0f) > 2) done = false;
        if (done) { homing = false; Console.println("Home reached"); }
      }
    }
    if (torqueOn) sendTargets();   // when frozen, keeps re-sending the held pose
  }

  if (now - lastPrint > 1000) {
    lastPrint = now;
    int v = 0;
    sts::read8(J[0].id, sts::REG_VOLT, v);
    Console.printf("[%s%s] speed %d  %.1f V  targets:", ctl ? "ctl " : "no-ctl ", enabled ? "LIVE" : (torqueOn ? "FROZEN" : "LIMP"), speedIdx + 1, v / 10.0);
    for (int i = 0; i < 6; i++) Console.printf(" %d", (int)target[i]);
    Console.println();
  }

  vTaskDelay(1);
}
