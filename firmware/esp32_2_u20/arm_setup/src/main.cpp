// arm_setup — SO-100 servo setup tool for ESP32 #2 (U20) on the Mango Control Hub Rev F
// Open the Serial Monitor at 115200 and type `help`.
#include <Arduino.h>
#include "sts_bus.h"

static const char *JOINT[7] = {"?", "shoulder_pan", "shoulder_lift", "elbow_flex",
                               "wrist_flex", "wrist_roll", "gripper"};
static const int MAX_SCAN_ID = 20;
static const int LIMIT_MARGIN = 15;   // counts kept inside the recorded range

static bool present[MAX_SCAN_ID + 1];
static int recMin[7], recMax[7];
static bool recorded = false;

static const char *jname(int id) { return (id >= 1 && id <= 6) ? JOINT[id] : "-"; }

static void scan() {
  int n = 0;
  Serial.println("Scanning IDs 1-20 ...");
  for (int id = 1; id <= MAX_SCAN_ID; id++) {
    present[id] = sts::ping(id);
    if (present[id]) {
      int pos = -1, volt = -1;
      sts::readPos(id, pos);
      sts::read8(id, sts::REG_VOLT, volt);
      Serial.printf("  ID %2d (%s)  pos %4d  %.1f V\n", id, jname(id), pos, volt / 10.0);
      n++;
    }
  }
  Serial.printf("%d servo(s) found.\n", n);
  if (n == 0) Serial.println("  None: check 5 V on J45 middle pin, the cable orientation (GND on the square pad), and that ESP32 #2 is the one you flashed.");
}

// Find which wiring the arm is on: kit board on J15 (either orientation), then the on-board J45 path.
static int countServos() { int n = 0; for (int id = 1; id <= 6; id++) if (sts::ping(id)) n++; return n; }
static bool autoPort() {
  struct Opt { const char *name; int tx, rx, dir; };
  const Opt opts[] = {{"KIT on J15 (TX GPIO8 pin4, RX GPIO9 pin3)", 8, 9, -1},
                      {"KIT on J15 swapped (TX GPIO9 pin3, RX GPIO8 pin4)", 9, 8, -1},
                      {"HUB on J45 (U21/U22)", 35, 36, 37}};
  for (const Opt &o : opts) {
    sts::begin(o.tx, o.rx, o.dir, true);
    bool echo = sts::detectEcho();
    sts::begin(o.tx, o.rx, o.dir, echo);
    int n = countServos();
    Serial.printf("  %-50s echo %-3s  -> %d servo(s)\n", o.name, echo ? "yes" : "no", n);
    if (n > 0) { Serial.printf("Using %s\n", o.name); return true; }
  }
  sts::begin(8, 9, -1, false);
  Serial.println("No servos on any wiring. Check 12 V on the kit board barrel jack, GND to J15 pin 1, and the two data wires.");
  return false;
}

static void info() {
  Serial.println(" ID  joint           pos   min   max  volt  temp  load");
  for (int id = 1; id <= 6; id++) {
    int pos, mn, mx, v, t, ld;
    if (!sts::readPos(id, pos)) { Serial.printf(" %2d  %-14s  -- no reply --\n", id, jname(id)); continue; }
    sts::read16(id, sts::REG_MIN_LIMIT, mn);
    sts::read16(id, sts::REG_MAX_LIMIT, mx);
    sts::read8(id, sts::REG_VOLT, v);
    sts::read8(id, sts::REG_TEMP, t);
    sts::read16(id, sts::REG_LOAD, ld);
    Serial.printf(" %2d  %-14s %5d %5d %5d %4.1f %5d %5d\n", id, jname(id), pos, mn, mx, v / 10.0, t, ld & 0x3FF);
  }
}

// Apply fn to one id, or to 1..6 when arg is "all".
template <typename F> static void forIds(const String &arg, F fn) {
  if (arg == "all") { for (int id = 1; id <= 6; id++) fn(id); }
  else { int id = arg.toInt(); if (id >= 1 && id <= 253) fn(id); else Serial.println("Bad ID"); }
}

static void setId(int oldId, int newId) {
  if (newId < 1 || newId > 253) { Serial.println("New ID must be 1-253"); return; }
  if (!sts::ping(oldId)) { Serial.printf("No servo answers at ID %d\n", oldId); return; }
  if (oldId != newId && sts::ping(newId)) { Serial.printf("ID %d is already taken on the bus. Connect ONE servo only.\n", newId); return; }
  sts::write8(oldId, sts::REG_LOCK, 0);
  sts::write8(oldId, sts::REG_ID, newId);
  delay(20);
  sts::write8(newId, sts::REG_LOCK, 1);
  delay(20);
  Serial.printf(sts::ping(newId) ? "OK: servo is now ID %d (%s). Label it.\n" : "FAILED: no reply at ID %d\n", newId, jname(newId));
}

static void setMid(int id) {
  sts::torque(id, false);
  sts::write8(id, sts::REG_LOCK, 0);
  sts::write8(id, sts::REG_TORQUE, 128);  // present position becomes 2048
  delay(30);
  sts::write8(id, sts::REG_LOCK, 1);
  int pos = -1;
  sts::readPos(id, pos);
  Serial.printf("ID %d (%s) centre set, now reads %d (should be about 2048)\n", id, jname(id), pos);
}

static void record() {
  Serial.println("RECORDING: torque is OFF. Move every joint slowly through its full safe range by hand.");
  Serial.println("Open and close the gripper fully. Press Enter when done.");
  for (int id = 1; id <= 6; id++) { sts::torque(id, false); recMin[id] = 4095; recMax[id] = 0; }
  uint32_t lastPrint = 0;
  while (true) {
    if (Serial.available()) { while (Serial.available()) Serial.read(); break; }
    for (int id = 1; id <= 6; id++) {
      int p;
      if (sts::readPos(id, p)) { recMin[id] = min(recMin[id], p); recMax[id] = max(recMax[id], p); }
    }
    if (millis() - lastPrint > 300) {
      lastPrint = millis();
      for (int id = 1; id <= 6; id++) Serial.printf("%d:%4d-%4d  ", id, recMin[id], recMax[id]);
      Serial.println();
    }
  }
  recorded = true;
  Serial.println("Recorded ranges:");
  for (int id = 1; id <= 6; id++) Serial.printf("  ID %d %-14s %4d .. %4d (%d counts)\n", id, jname(id), recMin[id], recMax[id], recMax[id] - recMin[id]);
  Serial.println("Type `save` to write these as limits (with a small margin), or `rec` to redo.");
}

static void saveLimits() {
  if (!recorded) { Serial.println("Run `rec` first."); return; }
  for (int id = 1; id <= 6; id++) {
    int mn = recMin[id] + LIMIT_MARGIN, mx = recMax[id] - LIMIT_MARGIN;
    if (mx - mn < 100) { Serial.printf("ID %d: range too small (%d..%d), skipped. Did it move?\n", id, recMin[id], recMax[id]); continue; }
    if (recMin[id] < 50 || recMax[id] > 4045) Serial.printf("ID %d: range touches 0/4095. Redo `mid` with the joint centred first.\n", id);
    bool ok = sts::eepromWrite16(id, sts::REG_MIN_LIMIT, mn) && sts::eepromWrite16(id, sts::REG_MAX_LIMIT, mx);
    Serial.printf("ID %d %-14s limits %4d .. %4d  %s\n", id, jname(id), mn, mx, ok ? "saved" : "FAILED");
  }
}


static void diag() {
  // 1) Echo test: our own transmission should come back through U22.
  uint8_t pkt[6] = {0xFF, 0xFF, 0x01, 0x02, 0x01, 0xFB};  // PING ID 1
  sts::flushInput();
  digitalWrite(sts::PIN_DIR, HIGH);
  sts::bus.write(pkt, 6);
  sts::bus.flush();
  digitalWrite(sts::PIN_DIR, LOW);
  uint8_t rx[64]; int n = 0; uint32_t t0 = millis();
  while (millis() - t0 < 20 && n < 64) if (sts::bus.available()) rx[n++] = sts::bus.read();
  Serial.printf("Echo/reply bytes after PING ID1 at 1M: %d :", n);
  for (int i = 0; i < n; i++) Serial.printf(" %02X", rx[i]);
  Serial.println();
  Serial.println(n == 0 ? "  -> NO echo: RX path (U22 / GPIO36) or wrong ESP32 / no 3.3V on buffers"
               : (n == 6 ? "  -> echo only: TX path works, no servo reply (power, data wire, baud, or IDs)"
                         : "  -> echo + reply bytes: something answered"));
  // 2) Idle line level: bus should idle HIGH (R58 pull-up)
  sts::bus.end();
  pinMode(sts::PIN_RX, INPUT);
  Serial.printf("RX pin idle level: %d (expect 1)\n", digitalRead(sts::PIN_RX));
  // 3) Try other baud rates with broadcast-free pings 1..6
  const uint32_t bauds[] = {1000000, 500000, 250000, 128000, 115200, 76800, 57600, 38400};
  for (uint32_t b : bauds) {
    sts::bus.begin(b, SERIAL_8N1, sts::PIN_RX, sts::PIN_TX);
    delay(5);
    Serial.printf("baud %7lu:", (unsigned long)b);
    for (int id = 0; id <= 10; id++) if (sts::ping(id)) Serial.printf(" ID%d", id);
    Serial.println();
    sts::bus.end();
  }
  sts::bus.begin(sts::BAUD, SERIAL_8N1, sts::PIN_RX, sts::PIN_TX);
}


static void pintest() {
  sts::bus.end();
  pinMode(sts::PIN_TX, OUTPUT); pinMode(sts::PIN_DIR, OUTPUT); pinMode(sts::PIN_RX, INPUT);
  Serial.println("Pin loop test (GPIO35 TX -> U21 -> bus -> U22 -> GPIO36 RX):");
  for (int dir = 0; dir <= 1; dir++) {
    digitalWrite(sts::PIN_DIR, dir);
    for (int tx = 0; tx <= 1; tx++) {
      digitalWrite(sts::PIN_TX, tx); delay(20);
      int r = 0; for (int i = 0; i < 20; i++) { r += digitalRead(sts::PIN_RX); delayMicroseconds(200); }
      Serial.printf("  DIR=%d TX=%d -> RX high %d/20\n", dir, tx, r);
    }
  }
  Serial.println("Expected: DIR=1 rows: RX follows TX (0/20 then 20/20). DIR=0 rows: RX high (bus pull-up) unless a servo drives it.");
  Serial.println("HOLDING DIR=1, TX=0 for 15 s: measure J45 DATA pin now (should be ~0 V).");
  digitalWrite(sts::PIN_DIR, 1); digitalWrite(sts::PIN_TX, 0); delay(15000);
  Serial.println("HOLDING DIR=1, TX=1 for 15 s: measure J45 DATA pin now (should be ~3.3 V).");
  digitalWrite(sts::PIN_TX, 1); delay(15000);
  digitalWrite(sts::PIN_DIR, 0);
  Serial.println("Released (DIR=0). J45 DATA should now idle high from R58.");
  sts::bus.begin(sts::BAUD, SERIAL_8N1, sts::PIN_RX, sts::PIN_TX);
}


static void rxprobe() {
  sts::bus.end();
  pinMode(sts::PIN_DIR, OUTPUT); digitalWrite(sts::PIN_DIR, LOW);
  int up = 0, dn = 0, fl = 0;
  pinMode(sts::PIN_RX, INPUT_PULLUP);  delay(5); for (int i = 0; i < 50; i++) { up += digitalRead(sts::PIN_RX); delayMicroseconds(100); }
  pinMode(sts::PIN_RX, INPUT_PULLDOWN); delay(5); for (int i = 0; i < 50; i++) { dn += digitalRead(sts::PIN_RX); delayMicroseconds(100); }
  pinMode(sts::PIN_RX, INPUT); delay(5); for (int i = 0; i < 50; i++) { fl += digitalRead(sts::PIN_RX); delayMicroseconds(100); }
  Serial.printf("GPIO36 high count /50: pull-up %d, pull-down %d, none %d\n", up, dn, fl);
  if (up > 45 && dn < 5) Serial.println("  -> GPIO36 is NOT connected to anything (open socket pin / joint between U22 pin 4 and the DevKit)");
  else if (up < 5 && dn < 5) Serial.println("  -> something drives GPIO36 LOW (U22 output low: U22 unpowered, wrong part, rotated, or damaged)");
  else if (up > 45 && dn > 45) Serial.println("  -> GPIO36 is driven HIGH (path looks good)");
  else Serial.println("  -> mixed / noisy");
  // also check DIR and TX pins are free
  sts::bus.begin(sts::BAUD, SERIAL_8N1, sts::PIN_RX, sts::PIN_TX);
}


static void dump(int id) {
  uint8_t d[70];
  bool ok = true;
  for (int a = 0; a < 70; a += 10) if (!sts::read(id, a, 10, d + a)) ok = false;
  if (!ok) { Serial.printf("ID %d: read failed\n", id); return; }
  Serial.printf("ID %d registers:\n", id);
  for (int a = 0; a < 70; a++) { Serial.printf("%3d:%3d ", a, d[a]); if (a % 10 == 9) Serial.println(); }
  Serial.printf("\n mode(33)=%d  maxTorque(16)=%d  torqueLimit(48)=%d  minV(15)=%d maxV(14)=%d  offset(31)=%d  acc(41)=%d goal(42)=%d speed(46)=%d torqueEn(40)=%d lock(55)=%d moving(66)=%d\n",
      d[33], d[16] | (d[17] << 8), d[48] | (d[49] << 8), d[15], d[14], d[31] | (d[32] << 8), d[41], d[42] | (d[43] << 8), d[46] | (d[47] << 8), d[40], d[55], d[66]);
}


static void hold(int dir, int tx, int sec) {
  sts::bus.end();
  pinMode(sts::PIN_TX, OUTPUT); pinMode(sts::PIN_DIR, OUTPUT); pinMode(sts::PIN_RX, INPUT);
  digitalWrite(sts::PIN_DIR, dir); digitalWrite(sts::PIN_TX, tx);
  Serial.printf("HOLD DIR=%d TX=%d for %d s ...\n", dir, tx, sec);
  for (int i = 0; i < sec; i++) { delay(1000); }
  Serial.printf("RX during hold end: %d\n", digitalRead(sts::PIN_RX));
  digitalWrite(sts::PIN_DIR, 0);
  sts::bus.begin(sts::BAUD, SERIAL_8N1, sts::PIN_RX, sts::PIN_TX);
  Serial.println("Released.");
}

static void help() {
  Serial.println(
      "\nCommands:\n"
      "  scan                 list servos on the bus (IDs 1-20)\n"
      "  setid <old> <new>    change an ID (ONE servo connected only)\n"
      "  info                 position, limits, volts, temp, load for IDs 1-6\n"
      "  torque <id|all> on|off\n"
      "  move <id> <0-4095>   torque on and move (keep it small: +/-100 at first)\n"
      "  mid <id|all>         set the present position as centre (2048); torque goes off\n"
      "  rec                  record each joint's range while you move it by hand\n"
      "  save                 write the recorded ranges as limits\n"
      "  nolimit <id|all>     remove limits (0..4095)\n"
      "  watch                stream positions until Enter\n"
      "  port                 re-detect wiring (kit board on J15 / hub J45)\n");
}

void setup() {
  Serial.begin(115200);
  delay(300);
  Serial.println("\n=== SO-100 servo setup (ESP32 #2) ===");
  Serial.println("Looking for the arm ...");
  autoPort();
  help();
}

void loop() {
  if (!Serial.available()) return;
  String line = Serial.readStringUntil('\n');
  line.trim();
  if (!line.length()) return;
  Serial.printf("> %s\n", line.c_str());

  int s1 = line.indexOf(' ');
  String cmd = s1 < 0 ? line : line.substring(0, s1);
  String rest = s1 < 0 ? "" : line.substring(s1 + 1);
  rest.trim();
  int s2 = rest.indexOf(' ');
  String a = s2 < 0 ? rest : rest.substring(0, s2);
  String b = s2 < 0 ? "" : rest.substring(s2 + 1);
  b.trim();

  if (cmd == "help") help();
  else if (cmd == "scan") scan();
  else if (cmd == "port") autoPort();
  else if (cmd == "diag") diag();
  else if (cmd == "pins") pintest();
  else if (cmd == "rx") rxprobe();
  else if (cmd == "hold") { int v[3]={1,0,30}; int k=0; String r=rest; while (k<3 && r.length()) { r.trim(); int sp=r.indexOf(' '); v[k++]=(sp<0?r:r.substring(0,sp)).toInt(); r = sp<0? "" : r.substring(sp+1);} hold(v[0],v[1],v[2]); }
  else if (cmd == "dump") dump(a.toInt());
  else if (cmd == "w8") { Serial.printf("w8 %s\n", sts::write8(a.toInt(), b.toInt(), rest.substring(rest.lastIndexOf(' ')+1).toInt()) ? "ok" : "fail"); }
  else if (cmd == "info") info();
  else if (cmd == "setid") setId(a.toInt(), b.toInt());
  else if (cmd == "torque") forIds(a, [&](int id) { Serial.printf("ID %d torque %s: %s\n", id, b.c_str(), sts::torque(id, b == "on") ? "ok" : "no reply"); });
  else if (cmd == "move") {
    int id = a.toInt(), pos = constrain(b.toInt(), 0, 4095);
    sts::torque(id, true);
    uint8_t ids[1] = {(uint8_t)id};
    int p[1] = {pos};
    sts::syncGoal(ids, p, 1, 400);
    Serial.printf("ID %d -> %d\n", id, pos);
  }
  else if (cmd == "mid") forIds(a, setMid);
  else if (cmd == "rec") record();
  else if (cmd == "save") saveLimits();
  else if (cmd == "nolimit") forIds(a, [](int id) {
    bool ok = sts::eepromWrite16(id, sts::REG_MIN_LIMIT, 0) && sts::eepromWrite16(id, sts::REG_MAX_LIMIT, 4095);
    Serial.printf("ID %d limits cleared: %s\n", id, ok ? "ok" : "no reply");
  });
  else if (cmd == "watch") {
    Serial.println("Press Enter to stop.");
    while (!Serial.available()) {
      for (int id = 1; id <= 6; id++) { int p = -1; sts::readPos(id, p); Serial.printf("%d:%4d  ", id, p); }
      Serial.println();
      delay(200);
    }
    while (Serial.available()) Serial.read();
  }
  else Serial.println("Unknown command. Type `help`.");
}
