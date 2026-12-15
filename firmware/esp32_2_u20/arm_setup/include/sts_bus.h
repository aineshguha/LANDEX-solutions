// sts_bus.h — Feetech STS3215 half-duplex bus driver for the Mango Control Hub Rev F
// ESP32 #2 (socket U20): SERVO_TX = GPIO35, SERVO_RX = GPIO36, SERVO_DIR = GPIO37 (high = transmit)
// Protocol: FF FF ID LEN INST PARAMS... CHK   (CHK = ~(ID+LEN+INST+PARAMS) & 0xFF), little-endian words.
// The board's receive buffer (U22) hears our own transmission, so every send() reads back and drops its echo.
#pragma once
#include <Arduino.h>

namespace sts {

// Two wiring options:
//  HUB: on-board half-duplex buffers U21/U22 -> J45 (TX 35, RX 36, DIR 37, echo on)
//  KIT: SO-100 kit servo driver board wired to J15 (GPIO8 / GPIO9, no DIR), echo auto-detected
static int PIN_TX = 35;
static int PIN_RX = 36;
static int PIN_DIR = 37;   // -1 = no direction pin
static bool ECHO = true;   // true = the RX line hears our own transmission
static const uint32_t BAUD = 1000000;

// Registers (STS3215)
enum : uint8_t {
  REG_ID = 5,
  REG_MIN_LIMIT = 9,    // 2 bytes, EEPROM
  REG_MAX_LIMIT = 11,   // 2 bytes, EEPROM
  REG_TORQUE = 40,      // 0 = off, 1 = on, 128 = set present position as centre (2048)
  REG_ACC = 41,
  REG_GOAL = 42,        // goal position (2), goal time (2), goal speed (2)
  REG_LOCK = 55,        // 0 = EEPROM unlocked, 1 = locked
  REG_POS = 56,         // present position (2)
  REG_LOAD = 60,        // present load (2)
  REG_VOLT = 62,        // present voltage, 0.1 V
  REG_TEMP = 63,        // present temperature, deg C
};
enum : uint8_t { INST_PING = 0x01, INST_READ = 0x02, INST_WRITE = 0x03, INST_SYNC_WRITE = 0x83 };
static const uint8_t BROADCAST = 0xFE;

static HardwareSerial &bus = Serial1;

inline void begin(int tx = PIN_TX, int rx = PIN_RX, int dir = PIN_DIR, bool echo = ECHO) {
  bus.end();
  PIN_TX = tx; PIN_RX = rx; PIN_DIR = dir; ECHO = echo;
  if (PIN_DIR >= 0) { pinMode(PIN_DIR, OUTPUT); digitalWrite(PIN_DIR, LOW); }
  bus.begin(BAUD, SERIAL_8N1, PIN_RX, PIN_TX);
  delay(5);
}

inline void flushInput() {
  while (bus.available()) bus.read();
}

// Send one packet, then swallow its echo.
inline void send(uint8_t id, uint8_t inst, const uint8_t *params, uint8_t n) {
  uint8_t buf[80];
  if (n > sizeof(buf) - 6) return;
  const uint8_t len = n + 2;
  buf[0] = 0xFF; buf[1] = 0xFF; buf[2] = id; buf[3] = len; buf[4] = inst;
  uint8_t sum = id + len + inst;
  for (uint8_t i = 0; i < n; i++) { buf[5 + i] = params[i]; sum += params[i]; }
  buf[5 + n] = ~sum;
  const int total = 6 + n;

  flushInput();
  if (PIN_DIR >= 0) digitalWrite(PIN_DIR, HIGH);
  bus.write(buf, total);
  bus.flush();                 // wait until the last bit is out
  if (PIN_DIR >= 0) digitalWrite(PIN_DIR, LOW);  // release the bus for the reply
  if (!ECHO) return;

  // Drop the echo of what we just sent.
  int got = 0;
  uint32_t t0 = micros();
  while (got < total && (micros() - t0) < 3000) {
    if (bus.available()) { bus.read(); got++; }
  }
}

// Send a PING to an unused ID and see whether our own bytes come back.
inline bool detectEcho() {
  const uint8_t pkt[6] = {0xFF, 0xFF, 0xFD, 0x02, INST_PING, (uint8_t)~(0xFD + 0x02 + INST_PING)};
  flushInput();
  if (PIN_DIR >= 0) digitalWrite(PIN_DIR, HIGH);
  bus.write(pkt, 6); bus.flush();
  if (PIN_DIR >= 0) digitalWrite(PIN_DIR, LOW);
  uint8_t got[6]; int n = 0; uint32_t t0 = micros();
  while (n < 6 && micros() - t0 < 2000) if (bus.available()) got[n++] = bus.read();
  return n == 6 && memcmp(got, pkt, 6) == 0;
}

// Read a status packet with n data bytes. Returns true if it is valid and from `id`.
inline bool readReply(uint8_t id, uint8_t *out, uint8_t n, uint8_t *err = nullptr) {
  // Header is FF FF, but the first FF can be lost right after the bus turns around,
  // so accept one or more FFs, then ID LEN ERR PARAMS CHK.
  uint8_t b[48];
  const int body = 4 + n;  // ID LEN ERR PARAMS CHK
  if (body > (int)sizeof(b)) return false;
  int got = 0;
  bool sawFF = false;
  uint32_t t0 = millis();
  while (got < body && (millis() - t0) < 6) {
    if (!bus.available()) continue;
    uint8_t c = bus.read();
    if (got == 0) {
      if (c == 0xFF) { sawFF = true; continue; }
      if (!sawFF) continue;
    }
    b[got++] = c;
  }
  if (got < body) return false;
  if (b[0] != id || b[1] != n + 2) return false;
  uint8_t sum = 0;
  for (int i = 0; i < 3 + n; i++) sum += b[i];
  if ((uint8_t)~sum != b[3 + n]) return false;
  if (err) *err = b[2];
  if (n && out) memcpy(out, b + 3, n);
  return true;
}

inline bool ping(uint8_t id) {
  send(id, INST_PING, nullptr, 0);
  return readReply(id, nullptr, 0);
}

inline bool read(uint8_t id, uint8_t addr, uint8_t n, uint8_t *out) {
  uint8_t p[2] = {addr, n};
  for (int attempt = 0; attempt < 3; attempt++) {
    send(id, INST_READ, p, 2);
    if (readReply(id, out, n)) return true;
  }
  return false;
}

inline bool write(uint8_t id, uint8_t addr, const uint8_t *data, uint8_t n) {
  uint8_t p[16];
  if (n > 15) return false;
  p[0] = addr;
  memcpy(p + 1, data, n);
  send(id, INST_WRITE, p, n + 1);
  if (id == BROADCAST) return true;
  return readReply(id, nullptr, 0);
}

inline bool write8(uint8_t id, uint8_t addr, uint8_t v) { return write(id, addr, &v, 1); }
inline bool write16(uint8_t id, uint8_t addr, uint16_t v) {
  uint8_t d[2] = {(uint8_t)(v & 0xFF), (uint8_t)(v >> 8)};
  return write(id, addr, d, 2);
}
inline bool read16(uint8_t id, uint8_t addr, int &v) {
  uint8_t d[2];
  if (!read(id, addr, 2, d)) return false;
  v = d[0] | (d[1] << 8);
  return true;
}
inline bool read8(uint8_t id, uint8_t addr, int &v) {
  uint8_t d;
  if (!read(id, addr, 1, &d)) return false;
  v = d;
  return true;
}

inline bool readPos(uint8_t id, int &pos) {
  if (!read16(id, REG_POS, pos)) return false;
  pos &= 0x0FFF;  // 0..4095
  return true;
}

// EEPROM writes need the lock opened and closed again.
inline bool eepromWrite16(uint8_t id, uint8_t addr, uint16_t v) {
  write8(id, REG_LOCK, 0);
  bool ok = write16(id, addr, v);
  write8(id, REG_LOCK, 1);
  return ok;
}

inline bool torque(uint8_t id, bool on) { return write8(id, REG_TORQUE, on ? 1 : 0); }

// Set goal position + speed for several servos in one packet (no replies).
inline void syncGoal(const uint8_t *ids, const int *pos, uint8_t count, uint16_t speed) {
  uint8_t p[2 + 6 * 7];
  if (count > 6) count = 6;
  p[0] = REG_GOAL;
  p[1] = 6;  // bytes per servo: pos(2) time(2) speed(2)
  int k = 2;
  for (uint8_t i = 0; i < count; i++) {
    int v = constrain(pos[i], 0, 4095);
    p[k++] = ids[i];
    p[k++] = v & 0xFF;
    p[k++] = v >> 8;
    p[k++] = 0; p[k++] = 0;            // time = 0 (use speed)
    p[k++] = speed & 0xFF;
    p[k++] = speed >> 8;
  }
  send(BROADCAST, INST_SYNC_WRITE, p, k);
}

}  // namespace sts
