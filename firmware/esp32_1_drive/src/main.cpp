// drive_test — Mango Control Hub Rev F, ESP32 #1 (U19): M1 (left) + M4 (right) bench test.
// Wheels OFF the ground. Every spin is capped at 60 % and stops on its own after a few seconds.
#include <Arduino.h>
#include <Wire.h>

// ---- pins (Programmer Handoff, ESP32 #1) ----
static const int PIN_M1_PWM = 4, PIN_M4_PWM = 17, PIN_M2_PWM = 6, PIN_M3_PWM = 15;
static const int PIN_SDA = 5, PIN_SCL = 7;
static const int PIN_EN_REQ = 47;   // high = request motors on (ANDed with E-stop in U28)
static const int PIN_ESTOP = 19;    // high = E-stop loop closed
static const int PIN_NFAULT = 2;    // low = a driver fault
static const int PIN_BAT = 1;       // battery / 6
static const int ENC1_A = 8, ENC1_B = 9, ENC4_A = 14, ENC4_B = 21;
static const uint8_t MCP = 0x20, IODIRA = 0x00, OLATA = 0x14, GPIOA = 0x12;
static const uint8_t BIT_M1 = 0, BIT_M4 = 3;
static const int PWM_FREQ = 20000, PWM_BITS = 10, PWM_MAX = 1023;
static const int CAP_PCT = 60;
static const uint32_t RAMP_MS = 400;          // 0 -> 100 %
static const uint32_t DEFAULT_RUN_MS = 2000, MAX_RUN_MS = 10000;

static bool mcpOk = false, armed = false, forceNoMcp = false;
static uint8_t dirBits = 0;
struct Motor { int pwmPin; uint8_t dirBit; float cur; float target; uint32_t stopAt; const char *name; };
static Motor mot[2] = {{PIN_M1_PWM, BIT_M1, 0, 0, 0, "M1"}, {PIN_M4_PWM, BIT_M4, 0, 0, 0, "M4"}};

// ---- encoders (interrupt quadrature) ----
static volatile long encCount[2] = {0, 0};
static volatile uint8_t encPrev[2] = {0, 0};
static const int8_t QTAB[16] = {0, -1, 1, 0, 1, 0, 0, -1, -1, 0, 0, 1, 0, 1, -1, 0};
static void IRAM_ATTR encIsr(int i, int a, int b) {
  uint8_t s = (digitalRead(a) << 1) | digitalRead(b);
  encCount[i] += QTAB[(encPrev[i] << 2) | s];
  encPrev[i] = s;
}
static void IRAM_ATTR isr1() { encIsr(0, ENC1_A, ENC1_B); }
static void IRAM_ATTR isr4() { encIsr(1, ENC4_A, ENC4_B); }

// ---- expander ----
static bool mcpWrite(uint8_t reg, uint8_t v) {
  Wire.beginTransmission(MCP); Wire.write(reg); Wire.write(v); return Wire.endTransmission() == 0;
}
static int mcpRead(uint8_t reg) {
  Wire.beginTransmission(MCP); Wire.write(reg); if (Wire.endTransmission(false) != 0) return -1;
  if (Wire.requestFrom((int)MCP, 1) != 1) return -1; return Wire.read();
}
static void setDir(int m, bool fwd) {
  uint8_t bit = 1 << mot[m].dirBit;
  dirBits = fwd ? (dirBits | bit) : (dirBits & ~bit);
  if (mcpOk) mcpWrite(OLATA, dirBits);
}

static float batteryV() {
  uint32_t s = 0; for (int i = 0; i < 16; i++) s += analogReadMilliVolts(PIN_BAT);
  return s / 16.0f * 6.0f / 1000.0f;
}
static bool ignoreEstop = false;
static bool estopClosed() { return ignoreEstop || digitalRead(PIN_ESTOP) == HIGH; }
static bool ignoreFault = false;
static bool faulted() { return !ignoreFault && digitalRead(PIN_NFAULT) == LOW; }

static void allStop() { for (auto &m : mot) { m.target = 0; m.cur = 0; ledcWrite(m.pwmPin, 0); } }
static void disarm(const char *why) {
  allStop(); digitalWrite(PIN_EN_REQ, LOW);
  if (armed) Serial.printf("DISARMED: %s\n", why);
  armed = false;
}

static void status() {
  Serial.printf("raw GPIO19=%d GPIO2=%d GPIO47=%d\n", digitalRead(PIN_ESTOP), digitalRead(PIN_NFAULT), digitalRead(PIN_EN_REQ));
  Serial.printf("E-stop: %s | nFAULT: %s | battery: %.2f V | U33 (0x20): %s | armed: %s\n",
                estopClosed() ? "closed (OK)" : "OPEN", faulted() ? "FAULT" : "ok", batteryV(),
                mcpOk ? "found" : "NOT FOUND", armed ? "yes" : "no");
  Serial.printf("Encoders: M1 %ld  M4 %ld   (A/B now: M1 %d%d  M4 %d%d)\n", encCount[0], encCount[1],
                digitalRead(ENC1_A), digitalRead(ENC1_B), digitalRead(ENC4_A), digitalRead(ENC4_B));
  Serial.printf("Motors: M1 %.0f%%  M4 %.0f%%   dir bits 0x%02X\n", mot[0].cur, mot[1].cur, dirBits);
}

static void i2cScan() {
  Serial.print("I2C devices:");
  int n = 0;
  for (uint8_t a = 1; a < 127; a++) { Wire.beginTransmission(a); if (Wire.endTransmission() == 0) { Serial.printf(" 0x%02X", a); n++; } }
  Serial.println(n ? "" : " none");
}

static void help() {
  Serial.println(
      "Commands (wheels off the ground):\n"
      "  status            E-stop, fault, battery, expander, encoders\n"
      "  arm / disarm      motor enable request (GPIO47)\n"
      "  m1 <pct> [ms]     left motor, -60..60 %, runs ms (default 2000, max 10000) then ramps to 0\n"
      "  m4 <pct> [ms]     right motor\n"
      "  both <pct> [ms]   both motors, same sign\n"
      "  stop              ramp nothing, cut PWM now\n"
      "  enc0              zero the encoder counts\n"
      "  watch             print encoders + status every 250 ms until Enter\n"
      "  i2c               scan the I2C bus\n"
      "  bat               battery reading");
}

static void run(int m, int pct, uint32_t ms) {
  if (!armed) { Serial.println("Not armed. Type `arm` first."); return; }
  pct = constrain(pct, -CAP_PCT, CAP_PCT);
  if (!mcpOk && pct < 0) { Serial.println("No expander: reverse not available. Use a positive %."); return; }
  ms = constrain(ms, (uint32_t)100, MAX_RUN_MS);
  Motor &mo = mot[m];
  bool fwd = pct >= 0;
  bool curFwd = dirBits & (1 << mo.dirBit);
  if (mo.cur != 0 && fwd != curFwd) {        // ramp to 0 before changing direction
    while (mo.cur > 0) { mo.cur = max(0.0f, mo.cur - 100.0f * 10 / RAMP_MS); ledcWrite(mo.pwmPin, mo.cur * PWM_MAX / 100); delay(10); }
  }
  if (mo.cur == 0) setDir(m, fwd);
  mo.target = abs(pct);
  mo.stopAt = millis() + ms;
  Serial.printf("%s -> %d %% (DIR bit %d) for %lu ms\n", mo.name, pct, fwd ? 1 : 0, (unsigned long)ms);
}

void setup() {
  // Safe state first
  pinMode(PIN_EN_REQ, OUTPUT); digitalWrite(PIN_EN_REQ, LOW);
  for (int p : {PIN_M1_PWM, PIN_M4_PWM, PIN_M2_PWM, PIN_M3_PWM}) { pinMode(p, OUTPUT); digitalWrite(p, LOW); }
  ledcAttach(PIN_M1_PWM, PWM_FREQ, PWM_BITS); ledcWrite(PIN_M1_PWM, 0);
  ledcAttach(PIN_M4_PWM, PWM_FREQ, PWM_BITS); ledcWrite(PIN_M4_PWM, 0);
  pinMode(PIN_ESTOP, INPUT_PULLDOWN);
  pinMode(PIN_NFAULT, INPUT_PULLUP);
  analogReadResolution(12);
  for (int p : {ENC1_A, ENC1_B, ENC4_A, ENC4_B}) pinMode(p, INPUT_PULLUP);
  encPrev[0] = (digitalRead(ENC1_A) << 1) | digitalRead(ENC1_B);
  encPrev[1] = (digitalRead(ENC4_A) << 1) | digitalRead(ENC4_B);
  attachInterrupt(ENC1_A, isr1, CHANGE); attachInterrupt(ENC1_B, isr1, CHANGE);
  attachInterrupt(ENC4_A, isr4, CHANGE); attachInterrupt(ENC4_B, isr4, CHANGE);

  Serial.begin(115200);
  delay(300);
  Wire.begin(PIN_SDA, PIN_SCL, 400000);
  mcpOk = mcpWrite(OLATA, 0x00) && mcpWrite(IODIRA, 0xC0);
  Serial.println("\n=== drive_test (ESP32 #1, U19) ===");
  status();
  help();
}

static bool readLine(String &out) {
  static String buf;
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\r') continue;
    if (c == '\n') { out = buf; buf = ""; out.trim(); return true; }
    buf += c;
  }
  return false;
}

static bool watching = false;
static uint32_t lastTick = 0, lastWatch = 0;

void loop() {
  // ---- safety ----
  if (armed && !estopClosed()) disarm("E-stop opened");
  if (armed && faulted()) disarm("nFAULT (driver fault)");

  // ---- ramp + timed stop ----
  uint32_t now = millis();
  if (now - lastTick >= 10) {
    lastTick = now;
    for (auto &m : mot) {
      if (m.target > 0 && (int32_t)(now - m.stopAt) >= 0) m.target = 0;
      float step = 100.0f * 10 / RAMP_MS;
      if (m.cur < m.target) m.cur = min(m.target, m.cur + step);
      else if (m.cur > m.target) m.cur = max(m.target, m.cur - step);
      ledcWrite(m.pwmPin, armed ? (uint32_t)(m.cur * PWM_MAX / 100) : 0);
    }
  }
  if (watching && now - lastWatch >= 250) {
    lastWatch = now;
    Serial.printf("M1 %5.0f%% enc %7ld | M4 %5.0f%% enc %7ld | estop %s fault %s\n", mot[0].cur, encCount[0], mot[1].cur,
                  encCount[1], estopClosed() ? "ok" : "OPEN", faulted() ? "YES" : "no");
  }

  String line;
  if (!readLine(line)) return;
  if (watching) { watching = false; Serial.println("(watch off)"); }
  if (!line.length()) return;
  Serial.printf("> %s\n", line.c_str());
  int sp = line.indexOf(' ');
  String cmd = sp < 0 ? line : line.substring(0, sp);
  String rest = sp < 0 ? "" : line.substring(sp + 1);
  int pct = rest.toInt();
  int sp2 = rest.indexOf(' ');
  uint32_t ms = sp2 < 0 ? DEFAULT_RUN_MS : rest.substring(sp2 + 1).toInt();

  if (cmd == "help") help();
  else if (cmd == "status") status();
  else if (cmd == "i2c") i2cScan();
  else if (cmd == "i2cx") {   // scan slowly, normal and swapped pin order
    int pairs[2][2] = {{PIN_SDA, PIN_SCL}, {PIN_SCL, PIN_SDA}};
    for (auto &pr : pairs) for (uint32_t hz : {10000u, 100000u}) {
      Wire.end(); Wire.begin(pr[0], pr[1], hz); delay(5);
      Serial.printf("SDA=GPIO%d SCL=GPIO%d @%lu Hz: ", pr[0], pr[1], (unsigned long)hz); i2cScan();
    }
    Wire.end(); Wire.begin(PIN_SDA, PIN_SCL, 100000);
    mcpOk = mcpWrite(OLATA, 0x00) && mcpWrite(IODIRA, 0xC0);
    Serial.printf("U33 %s\n", mcpOk ? "found" : "NOT found");
  }
  else if (cmd == "lines") {   // are SDA/SCL pulled up by the board's 3.3 V rail (R65/R66)?
    Wire.end();
    for (int p : {PIN_SDA, PIN_SCL, ENC1_A, ENC1_B, ENC4_A, ENC4_B, PIN_ESTOP}) {
      pinMode(p, INPUT_PULLDOWN); delay(2); int dn = digitalRead(p);
      pinMode(p, INPUT); delay(2); int fl = digitalRead(p);
      Serial.printf("  GPIO%-2d  with pull-down: %d   floating: %d\n", p, dn, fl);
    }
    for (int p : {ENC1_A, ENC1_B, ENC4_A, ENC4_B}) pinMode(p, INPUT_PULLUP);
    pinMode(PIN_ESTOP, INPUT_PULLDOWN);
    Wire.begin(PIN_SDA, PIN_SCL, 100000);
    mcpOk = mcpWrite(OLATA, 0x00) && mcpWrite(IODIRA, 0xC0);
    Serial.printf("(1 with pull-down = a board pull-up is powered.) Re-init I2C at 100 kHz: U33 %s\n", mcpOk ? "found" : "NOT found");
  }
  else if (cmd == "bat") Serial.printf("Battery %.2f V (pin %d mV raw avg x6)\n", batteryV(), PIN_BAT);
  else if (cmd == "enc0") { encCount[0] = 0; encCount[1] = 0; Serial.println("Encoders zeroed"); }
  else if (cmd == "watch") { watching = true; Serial.println("Watching. Press Enter to stop."); }
  else if (cmd == "arm") {
    if (!estopClosed()) Serial.println("Can't arm: E-stop loop is OPEN (GPIO19 low). Close/wire CN22.");
    else if (faulted()) Serial.println("Can't arm: nFAULT is low.");
    else if (!mcpOk && !forceNoMcp) Serial.println("Can't arm: expander U33 not found. Use `arm!` to arm anyway (one direction only).");
    else { allStop(); digitalWrite(PIN_EN_REQ, HIGH); armed = true; delay(5);
           Serial.println("ARMED. D6 should be on."); if (faulted()) disarm("nFAULT right after arming"); }
  }
  else if (cmd == "estopoff") { ignoreEstop = true; Serial.println("E-stop SENSE ignored in software (bench only). The hardware AND gate still needs the loop closed: watch D6 when armed."); }
  else if (cmd == "faultoff") { ignoreFault = true; Serial.println("nFAULT ignored (bench only)."); }
  else if (cmd == "faulton") { ignoreFault = false; Serial.println("nFAULT checks back on."); }
  else if (cmd == "estopon") { ignoreEstop = false; Serial.println("E-stop sense back on."); }
  else if (cmd == "arm!") { forceNoMcp = true; Serial.println("Expander check skipped: motors run in their default direction only."); line = "arm"; cmd = "arm";
    if (!estopClosed()) Serial.println("Can't arm: E-stop loop is OPEN (GPIO19 low). Close/wire CN22.");
    else if (faulted()) Serial.println("Can't arm: nFAULT is low.");
    else { allStop(); digitalWrite(PIN_EN_REQ, HIGH); armed = true; delay(5); Serial.println("ARMED (no expander). D6 should be on."); if (faulted()) disarm("nFAULT right after arming"); } }
  else if (cmd == "disarm") { disarm("command"); Serial.println("Disarmed."); }
  else if (cmd == "stop") { allStop(); Serial.println("Stopped."); }
  else if (cmd == "m1") run(0, pct, ms);
  else if (cmd == "m4") run(1, pct, ms);
  else if (cmd == "both") { run(0, pct, ms); run(1, pct, ms); }
  else Serial.println("Unknown. Type help.");
}
