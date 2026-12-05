// Host-side simulation of remkey.ino. Build twice (station and client role):
//   g++ -std=c++17 -I. -I../../firmware/remkey -DREMKEY_ROLE=2 sim_test.cpp -o sim_station
//   g++ -std=c++17 -I. -I../../firmware/remkey -DREMKEY_ROLE=1 sim_test.cpp -o sim_client
#include "Arduino.h"
#include <cstdio>
#include <functional>

SimState sim;
MockSerial Serial;

#include "remkey.ino"

void digitalWrite(int p, int v) {
  if (p == PIN_KEY_OUT && sim.pinOut[p] != v) sim.keyLog.push_back({sim.now, v});
  if (p == PIN_PTT_OUT && sim.pinOut[p] != v) sim.pttLog.push_back({sim.now, v});
  sim.pinOut[p] = v;
}

static int failures = 0;
#define CHECK(cond, ...)                                   \
  do {                                                     \
    if (!(cond)) {                                         \
      failures++;                                          \
      std::printf("  FAIL %s:%d: ", __FILE__, __LINE__);   \
      std::printf(__VA_ARGS__);                            \
      std::printf("\n");                                   \
    }                                                      \
  } while (0)

static void step(uint32_t ms = 1) {
  for (uint32_t i = 0; i < ms; i++) {
    sim.now++;
    loop();
  }
}

// step until cond() or timeout; returns true if cond met
static bool until(std::function<bool()> cond, uint32_t timeoutMs) {
  for (uint32_t i = 0; i < timeoutMs; i++) {
    if (cond()) return true;
    step();
  }
  return cond();
}

static void reset() {
  sim = SimState();
  Serial.out.clear();
  Serial.in.clear();
  // reset sketch state
  qClear();
  tState = T_IDLE;
  pState = P_IDLE;
  dLen = 0;
  wordPending = false;
  textWasBusy = false;
  ditLatch = dahLatch = false;
  lastElem = E_NONE;
  btnLast = btnStable = HIGH;
  sidetoneOn = DEFAULT_SIDETONE;
  paddleKeysOut = DEFAULT_PADDLE_OUT;
  wdogEnabled = DEFAULT_WDOG;
  pttOn = ledOn = keyDown = false;
  keyReports = false;
  relPending = relHang = false;
  pttHangMs = PTT_HANG_MS;
  setup();
  Serial.out.clear();
}

static void send(const std::string &line) { Serial.feed(line + "\n"); step(); }

static std::string decodedText() {
  std::string r;
  const std::string &o = Serial.out;
  size_t pos = 0;
  while ((pos = o.find("K:", pos)) != std::string::npos) {
    size_t eol = o.find("\r\n", pos);
    r += o.substr(pos + 2, eol - pos - 2);
    pos = eol;
  }
  return r;
}

// Is the sounding element visible? (station: KEY OUT pin; client: sidetone)
static bool sounding() {
  return REMKEY_ROLE == ROLE_STATION ? sim.pinOut[PIN_KEY_OUT] == HIGH : sim.toneOn;
}

// Operator model: tap each element, releasing once it starts sounding.
static void paddleSend(const std::string &text) {
  for (char c : text) {
    if (c == ' ') { step(4 * ditMs); continue; }
    char pat[MAX_PAT + 1];
    if (!lookupPattern(c, pat)) continue;
    for (char *p = pat; *p; p++) {
      int pin = (*p == '-') ? PIN_DAH : PIN_DIT;
      sim.pinIn[pin] = LOW;
      until([] { return sounding(); }, 500);
      step(ditMs / 2);
      sim.pinIn[pin] = HIGH;
      until([] { return !sounding(); }, 500);
    }
    step(3 * ditMs);  // operator's character gap
  }
}

static uint32_t totalKeyDown() {
  uint32_t total = 0, downAt = 0;
  for (auto &e : sim.keyLog) {
    if (e.second == HIGH) downAt = e.first;
    else total += e.first - downAt;
  }
  return total;
}

static int keyDownCount() {
  int n = 0;
  for (auto &e : sim.keyLog) if (e.second == HIGH) n++;
  return n;
}

// ---------------------------------------------------------------------------
static void test_paddle_decode() {
  std::printf("paddle decode\n");
  reset();
  send("W:20");
  paddleSend("CQ TEST K2UA");
  step(10 * ditMs);
  std::string d = decodedText();
  CHECK(d == "CQ TEST K2UA ", "decoded '%s'", d.c_str());
}

static void test_paddle_unknown_pattern() {
  std::printf("paddle unknown pattern\n");
  reset();
  send("W:20");
  // SK is not in the table: ...-.-
  for (char e : std::string("...-.-")) {
    int pin = (e == '-') ? PIN_DAH : PIN_DIT;
    sim.pinIn[pin] = LOW;
    until([] { return sounding(); }, 500);
    step(ditMs / 2);
    sim.pinIn[pin] = HIGH;
    until([] { return !sounding(); }, 500);
  }
  step(4 * ditMs);
  std::string d = decodedText();
  CHECK(d.rfind("{...-.-}", 0) == 0, "decoded '%s'", d.c_str());
}

static void test_iambic_squeeze() {
  std::printf("iambic squeeze\n");
  reset();
  send("W:20");
  // squeeze both paddles, dit first -> alternating .-.- ; release after 4 elements
  sim.pinIn[PIN_DIT] = LOW;
  step(2);
  sim.pinIn[PIN_DAH] = LOW;
  int elements = 0;
  bool was = false;
  for (int i = 0; i < 2000 && elements < 4; i++) {
    step();
    bool s = sounding();
    if (s && !was) elements++;
    was = s;
  }
  // release partway through the 4th element (a dah): iambic B completes one
  // more opposite element, giving .-.-. (AR, sent as '+'); iambic A stops.
  step(ditMs);
  sim.pinIn[PIN_DIT] = HIGH;
  sim.pinIn[PIN_DAH] = HIGH;
  step(10 * ditMs);
  std::string d = decodedText();
#if KEYER_MODE_B
  CHECK(d == "+ ", "decoded '%s'", d.c_str());
#else
  CHECK(d == "{.-.-} ", "decoded '%s'", d.c_str());
#endif
}

static void test_text_timing() {
  std::printf("text timing (PARIS @20wpm)\n");
  reset();
  send("W:20");
  uint32_t t0 = sim.now;
  send("T:PARIS");
  bool done = until([] { return Serial.out.find("D\r\n") != std::string::npos; }, 10000);
  uint32_t elapsed = sim.now - t0;
  (void)elapsed;
#if REMKEY_ROLE == ROLE_STATION
  CHECK(done, "no D after PARIS");
  // 46 units: 31 element/gap units + 5 char gaps of 3
  CHECK(elapsed >= 46 * 60 && elapsed <= 46 * 60 + 10, "elapsed %u ms", elapsed);
  uint32_t down = totalKeyDown();
  CHECK(down >= 22 * 60 - 2 && down <= 22 * 60 + 2, "key down %u ms", down);
  CHECK(keyDownCount() == 14, "elements %d", keyDownCount());
#else
  CHECK(done, "client should still send queued text (sidetone)");
#endif
}

static void test_raw_pattern_and_space() {
  std::printf("raw pattern + word space\n");
  reset();
  send("W:20");
  send("T:E {...-.-}");
  until([] { return Serial.out.find("D\r\n") != std::string::npos; }, 10000);
#if REMKEY_ROLE == ROLE_STATION
  CHECK(keyDownCount() == 7, "elements %d", keyDownCount());
  // E down at t, raw starts after 1 + 3 + 4 = 8 units
  uint32_t gap = sim.keyLog[2].first - sim.keyLog[0].first;
  CHECK(gap >= 8 * 60 - 1 && gap <= 8 * 60 + 1, "E->SK start %u ms", gap);
#endif
}

static void test_tune_and_cap() {
  std::printf("tune + cap\n");
  reset();
  send("U:2000");
  CHECK(sim.pinOut[PIN_KEY_OUT] == HIGH, "tune not keyed");
  until([] { return Serial.out.find("D\r\n") != std::string::npos; }, 5000);
  CHECK(sim.pinOut[PIN_KEY_OUT] == LOW, "tune stuck");
  uint32_t down = totalKeyDown();
  CHECK(down >= 1999 && down <= 2002, "tune %u ms", down);

  reset();
  send("G:0");
  send("U:60000");
  step(30005);
  CHECK(sim.pinOut[PIN_KEY_OUT] == LOW, "tune not capped");
}

static void test_watchdog() {
  std::printf("watchdog\n");
  reset();
  send("G:1");
  send("P:1");
  CHECK(sim.pinOut[PIN_PTT_OUT] == HIGH, "PTT not on");
  // heartbeats keep it up
  for (int i = 0; i < 5; i++) { step(1000); send("H"); }
  CHECK(sim.pinOut[PIN_PTT_OUT] == HIGH, "PTT dropped with heartbeats");
  // Regression: a heartbeat handled a tick after the loop sampled millis()
  // leaves lastRxMs one ms ahead of `now`; that must not fire the watchdog.
  lastRxMs = sim.now + 1;
  serviceWatchdog(sim.now);
  CHECK(sim.pinOut[PIN_PTT_OUT] == HIGH && Serial.out.find("!:WDOG") == std::string::npos,
        "watchdog fired on a fresh heartbeat (unsigned wrap)");
  send("H");
  step(3100);
  CHECK(sim.pinOut[PIN_PTT_OUT] == LOW, "PTT not dropped by watchdog");
  CHECK(Serial.out.find("!:WDOG") != std::string::npos, "no WDOG message");

  reset();
  send("G:1");
  send("T:CQ CQ CQ CQ CQ CQ CQ CQ CQ CQ");
  step(3200);
  CHECK(sim.pinOut[PIN_KEY_OUT] == LOW && qLen == 0, "keying not stopped by watchdog");
}

static void test_paddle_aborts_text() {
  std::printf("paddle aborts text\n");
  reset();
  send("W:20");
  send("T:CQ CQ CQ CQ");
  step(500);
  sim.pinIn[PIN_DIT] = LOW;
  step(30);
  sim.pinIn[PIN_DIT] = HIGH;
  step(500);
  CHECK(qLen == 0, "queue not cleared (%d)", qLen);
}

static size_t countOf(const char *needle) {
  size_t n = 0, pos = 0;
  while ((pos = Serial.out.find(needle, pos)) != std::string::npos) { n++; pos += strlen(needle); }
  return n;
}

// Hold one paddle for exactly n elements (released partway through the n-th).
// Returns true if a K: line had already been emitted before the release.
static bool holdPaddle(int pin, int n) {
  size_t before = Serial.out.size();
  sim.pinIn[pin] = LOW;
  for (int i = 0; i < n; i++) {
    until([] { return sounding(); }, 1000);
    if (i < n - 1) until([] { return !sounding(); }, 1000);
  }
  bool early = Serial.out.find("K:", before) != std::string::npos;
  step(ditMs / 2);
  sim.pinIn[pin] = HIGH;
  until([] { return !sounding(); }, 1000);
  step(10 * ditMs);       // let the last piece (and the word space) come out
  return early;
}

static void test_long_runs_stream() {
  std::printf("long element runs stream out\n");
  struct { int n; const char *want; } dah[] = {
    {5, "0 "}, {6, "0T "}, {7, "0M "}, {9, "0{----} "}, {10, "00 "}, {23, "0000O "},
  };
  for (auto &c : dah) {
    reset();
    send("W:20");
    bool early = holdPaddle(PIN_DAH, c.n);
    std::string d = decodedText();
    CHECK(d == c.want, "%d dahs decoded as '%s', want '%s'", c.n, d.c_str(), c.want);
    CHECK(early == (c.n > 5), "%d dahs: streamed=%d", c.n, (int)early);
  }
  // first 0 goes out as the 6th dah starts, not when the paddle is released
  reset();
  send("W:20");
  sim.pinIn[PIN_DAH] = LOW;
  for (int i = 0; i < 6; i++) {
    until([] { return sounding(); }, 1000);
    if (i < 5) until([] { return !sounding(); }, 1000);
  }
  CHECK(decodedText() == "0", "6th dah: '%s'", decodedText().c_str());
  sim.pinIn[PIN_DAH] = HIGH;
  step(20 * ditMs);
  // a held dit paddle: full 10-element patterns go out as they fill; nothing lost
  reset();
  send("W:20");
  holdPaddle(PIN_DIT, 25);
  std::string d = decodedText();
  CHECK(d == "{..........}{..........}5 ", "25 dits: '%s'", d.c_str());
  // ordinary characters are unchanged, including 0 and 8-dit HH
  reset();
  send("W:20");
  paddleSend("0 50");
  step(10 * ditMs);
  d = decodedText();
  CHECK(d == "0 50 ", "normal 0s: '%s'", d.c_str());
}

static void test_ptt_button() {
  std::printf("ptt button\n");
  reset();
  sim.pinIn[PIN_PTT_BTN] = LOW;
  step(5);
  sim.pinIn[PIN_PTT_BTN] = HIGH;   // bounce
  step(3);
  sim.pinIn[PIN_PTT_BTN] = LOW;
  step(60);
  sim.pinIn[PIN_PTT_BTN] = HIGH;
  step(60);
  size_t n = 0, pos = 0;
  while ((pos = Serial.out.find("B:P", pos)) != std::string::npos) { n++; pos += 3; }
  CHECK(n == 1, "B:P count %zu", n);
  CHECK(countOf("B:R") == 1, "B:R count %d: %s", (int)countOf("B:R"), Serial.out.c_str());
  CHECK(Serial.out.find("B:P") < Serial.out.find("B:R"), "B:R before B:P");

  // latching switch left ON at power-up: report B:H, never a fresh B:P
  sim = SimState();
  sim.pinIn[PIN_PTT_BTN] = LOW;
  Serial.out.clear();
  setup();
  step(100);
  CHECK(Serial.out.find("B:H") != std::string::npos, "no B:H at boot: %s", Serial.out.c_str());
  CHECK(countOf("B:P") == 0, "switch on at boot reported as a press");
  sim.pinIn[PIN_PTT_BTN] = HIGH;           // switch off, then on again
  step(60);
  sim.pinIn[PIN_PTT_BTN] = LOW;
  step(60);
  CHECK(countOf("B:R") == 1 && countOf("B:P") == 1, "cycle after boot: %s", Serial.out.c_str());
}

static void test_client_paddle_does_not_key_rig() {
#if REMKEY_ROLE == ROLE_CLIENT
  std::printf("client paddle sidetone only\n");
  reset();
  send("W:20");
  paddleSend("E");
  CHECK(sim.keyLog.empty(), "client paddle drove KEY OUT");
#endif
}


// P:0 is a graceful release: queued CW finishes, then PTT is held 2 s more.
static void test_ptt_release() {
  std::printf("ptt graceful release\n");
  reset();
  send("G:0");
  send("W:20");
  send("P:1");
  CHECK(sim.pinOut[PIN_PTT_OUT] == HIGH && countOf("P:1\r\n") == 1, "PTT on / report");
  send("T:CQ CQ");                       // 7 + 7 + 7 units + spaces: about 1.9 s at 20 WPM
  step(200);
  send("P:0");                           // operator lets go while CW is still queued
  bool dropped_early = false;
  uint32_t t0 = sim.now;
  while (!(qLen == 0 && tState == T_IDLE)) {
    step();
    if (sim.pinOut[PIN_PTT_OUT] == LOW) dropped_early = true;
    if (sim.now - t0 > 5000) break;
  }
  CHECK(!dropped_early, "PTT dropped while CW was still being sent");
  uint32_t drained = sim.now;
  until([] { return sim.pinOut[PIN_PTT_OUT] == LOW; }, 5000);
  uint32_t hang = sim.now - drained;
  CHECK(hang >= 1995 && hang <= 2010, "hang %u ms", hang);
  CHECK(countOf("P:0\r\n") == 1, "P:0 report missing");

  // CW arriving during the hang is keyed and restarts the hold
  reset();
  send("G:0");
  send("W:20");
  send("P:1");
  send("P:0");                           // nothing queued: hang starts at once
  step(1500);
  CHECK(sim.pinOut[PIN_PTT_OUT] == HIGH, "dropped before hang ended");
  send("T:K");                           // late character (e.g. last one off the paddle)
  until([] { return keyDown; }, 50);
  CHECK(keyDown && sim.pinOut[PIN_PTT_OUT] == HIGH, "late character not keyed with PTT");
  until([] { return qLen == 0 && tState == T_IDLE; }, 2000);
  uint32_t t1 = sim.now;
  until([] { return sim.pinOut[PIN_PTT_OUT] == LOW; }, 5000);
  CHECK(sim.now - t1 >= 1995, "hang not restarted after late CW (%u ms)", sim.now - t1);

  // P:1 during the hang cancels the release
  reset();
  send("G:0");
  send("P:1");
  send("P:0");
  step(1000);
  send("P:1");
  step(5000);
  CHECK(sim.pinOut[PIN_PTT_OUT] == HIGH, "P:1 did not cancel the release");

  // O drops immediately and flushes text
  send("T:CQ CQ CQ");
  step(100);
  send("O");
  CHECK(sim.pinOut[PIN_PTT_OUT] == LOW && qLen == 0 && !keyDown, "O not immediate");

  // watchdog is immediate even during a release
  reset();
  send("G:1");
  send("P:1");
  send("T:CQ CQ CQ CQ CQ CQ");
  send("P:0");
  step(3100);                            // no host traffic
  CHECK(sim.pinOut[PIN_PTT_OUT] == LOW && qLen == 0, "watchdog did not override release");

  // J sets the hang time
  reset();
  send("G:0");
  send("J:500");
  send("P:1");
  send("P:0");
  step(400);
  CHECK(sim.pinOut[PIN_PTT_OUT] == HIGH, "J:500 dropped too early");
  step(200);
  CHECK(sim.pinOut[PIN_PTT_OUT] == LOW, "J:500 did not drop");

  // P:0 with PTT already off does nothing
  reset();
  send("P:0");
  CHECK(!relPending && countOf("P:0") == 0, "P:0 while off had an effect");
}

#if REMKEY_ROLE == ROLE_CLIENT
// The PTT button flushes a finished-but-unreported character first.
static void test_button_flushes_char() {
  std::printf("ptt button flushes pending char\n");
  reset();
  send("W:20");
  sim.pinIn[PIN_DAH] = LOW;              // T
  until([] { return sounding(); }, 100);
  step(20);
  sim.pinIn[PIN_DAH] = HIGH;
  until([] { return pState == P_IDLE; }, 500);
  CHECK(dLen == 1, "char not pending (dLen %d)", dLen);
  sim.pinIn[PIN_PTT_BTN] = LOW;          // press within 2 dits of the last element
  step(30);
  size_t k = Serial.out.find("K:T"), b = Serial.out.find("B:P");
  CHECK(k != std::string::npos && b != std::string::npos && k < b, "K:T not before B:P: %s",
        Serial.out.c_str());
  sim.pinIn[PIN_PTT_BTN] = HIGH;
  step(100);
  CHECK(countOf("K:T") == 1, "char reported twice");
}
#endif

// On-board LED mirrors every keyed element (active-low by default); PTT goes to D12.
static void test_leds() {
  std::printf("leds\n");
  reset();
  const int off = LED_ACTIVE_LOW ? HIGH : LOW, on = LED_ACTIVE_LOW ? LOW : HIGH;
  CHECK(sim.pinOut[PIN_LED] == off, "LED not off after reset");
  send("W:20");
  send("T:E");
  until([] { return keyDown; }, 100);
  CHECK(sim.pinOut[PIN_LED] == on, "LED not on during text element");
  until([] { return !keyDown; }, 200);
  CHECK(sim.pinOut[PIN_LED] == off, "LED not off after text element");
  sim.pinIn[PIN_DIT] = LOW;
  until([] { return keyDown; }, 100);
  CHECK(sim.pinOut[PIN_LED] == on, "LED not on during paddle element");
  sim.pinIn[PIN_DIT] = HIGH;
  step(200);
  CHECK(sim.pinOut[PIN_LED] == off, "LED not off after paddle");
  send("G:0");
  send("P:1");
  CHECK(sim.pinOut[PIN_PTT_LED] == HIGH && sim.pinOut[PIN_LED] == off, "PTT LED wrong");
  send("O");
  send("L:1");
  CHECK(sim.pinOut[PIN_PTT_LED] == HIGH, "L:1 did not light PTT LED");
  send("L:0");
  CHECK(sim.pinOut[PIN_PTT_LED] == LOW, "L:0 did not clear PTT LED");
}

// Z:1 -> every key-down/up is reported as Y:1/Y:0 (Mac sidetone), in order,
// for paddle and for text; Z:0 (the default) reports nothing.
static void test_key_reports() {
  reset();
  paddleSend("E");
  CHECK(countOf("Y:") == 0, "key events reported without Z:1");
  reset();
  send("Z:1");
  paddleSend("A");                  // .-  -> two elements
  CHECK(countOf("Y:1") == 2 && countOf("Y:0") == 2, "paddle: %zu down %zu up",
        countOf("Y:1"), countOf("Y:0"));
  size_t d = Serial.out.find("Y:1"), u = Serial.out.find("Y:0");
  CHECK(d != std::string::npos && u != std::string::npos && d < u, "Y:1 must come before Y:0");
  Serial.out.clear();
  send("T:I");                      // ..  -> two elements
  until([] { return tState == T_IDLE && qLen == 0 && !keyDown; }, 3000);
  CHECK(countOf("Y:1") == 2 && countOf("Y:0") == 2, "text: %zu down %zu up",
        countOf("Y:1"), countOf("Y:0"));
  send("Z:0");
  Serial.out.clear();
  paddleSend("E");
  CHECK(countOf("Y:") == 0, "key events still reported after Z:0");
}

static void test_status() {
  std::printf("status/version\n");
  reset();
  send("?");
  CHECK(Serial.out.find("S:v=" FW_VERSION) != std::string::npos, "status: %s", Serial.out.c_str());
  send("V");
  CHECK(Serial.out.find("V:remkey") != std::string::npos, "version missing");
}

int main() {
  std::printf("== remkey firmware sim, role=%s ==\n", REMKEY_ROLE == ROLE_CLIENT ? "client" : "station");
  test_paddle_decode();
  test_paddle_unknown_pattern();
  test_iambic_squeeze();
  test_text_timing();
  test_raw_pattern_and_space();
#if REMKEY_ROLE == ROLE_STATION
  test_tune_and_cap();
  test_watchdog();
#endif
  test_paddle_aborts_text();
  test_ptt_button();
  test_long_runs_stream();
  test_client_paddle_does_not_key_rig();
  test_key_reports();
  test_leds();
  test_ptt_release();
#if REMKEY_ROLE == ROLE_CLIENT
  test_button_flushes_char();
#endif
  test_status();
  std::printf(failures ? "FAILED: %d\n" : "ALL PASSED\n", failures);
  return failures ? 1 : 0;
}
