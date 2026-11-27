const state = { stations: [], trains: [], selectedTrain: null, requestKey: null };
const byId = (id) => document.getElementById(id);

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;",
  })[character]);
}

async function api(url, options = {}) {
  const response = await fetch(url, { ...options, headers: { "Content-Type": "application/json", ...(options.headers || {}) } });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
  return data;
}

function localDate(offsetDays = 0) {
  const day = new Date(); day.setDate(day.getDate() + offsetDays);
  return new Date(day.getTime() - day.getTimezoneOffset() * 60_000).toISOString().slice(0, 10);
}
function formatDate(value) {
  if (!value) return "";
  return new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", year: "numeric" }).format(new Date(`${value}T00:00:00`));
}
function money(value) { return new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 }).format(Number(value || 0)); }
function setDatabaseStatus(status, label) {
  const dot = document.querySelector(".status-dot");
  dot.classList.remove("online", "offline");
  if (status === "online") dot.classList.add("online");
  if (status === "offline") dot.classList.add("offline");
  byId("db-status").textContent = label;
}
function accountMessage(text, error = false) { const el=byId("account-feedback"); el.textContent=text; el.classList.toggle("error",error); el.classList.toggle("hidden",!text); }
function formObject(form) { return Object.fromEntries(new FormData(form).entries()); }
async function loadAccount() {
  try {
    const result=await api("/api/auth/me"), signed=Boolean(result.user);
    byId("account-forms").classList.toggle("hidden",signed); byId("account-dashboard").classList.toggle("hidden",!signed);
    byId("account-heading").textContent=signed?`Welcome, ${result.user.full_name}`:"Sign in or create an account";
    byId("account-summary").textContent=signed?`${result.user.email} · ${result.user.phone||"No phone on file"}`:"Create an account to keep your booking history together.";
    byId("account-nav").textContent=signed?"My account / Logout":"Login / Register";
    if(signed){const d=await api("/api/account/dashboard");byId("account-booking-count").textContent=`${d.total_bookings} booking(s) in your history.`;byId("account-bookings").innerHTML=d.bookings.map(b=>`<div class="account-booking"><b>${escapeHtml(b.pnr||"Booking")}</b> · ${escapeHtml(b.status)} · ${escapeHtml(b.train_name)} (${escapeHtml(b.train_no)})<br>${escapeHtml(b.from_station)} → ${escapeHtml(b.to_station)} · ${escapeHtml(formatDate(b.journey_date))}</div>`).join("")||"<p>No bookings yet.</p>";}
  } catch(e){accountMessage(e.message,true);}
}
function setMessage(message, isError = false) {
  const target = byId("search-message"); target.textContent = message;
  target.classList.toggle("error", isError); target.classList.toggle("hidden", !message);
}
function currentSearch() { return { from_code: byId("from-station").value, to_code: byId("to-station").value, journey_date: byId("journey-date").value }; }
function stationSelectOptions() { return state.stations.map((station) => `<option value="${escapeHtml(station.code)}">${escapeHtml(station.name)}</option>`).join(""); }

async function loadStations() {
  state.stations = await api("/api/stations");
  const options = stationSelectOptions(); byId("from-station").innerHTML = options; byId("to-station").innerHTML = options;
  byId("from-station").value = "MS"; byId("to-station").value = "MDU";
  byId("journey-date").min = localDate(); byId("journey-date").max = localDate(120); byId("journey-date").value = localDate(1);
}

function renderClassChips(classes) {
  return classes.map((item) => `<div class="class-chip"><b>${escapeHtml(item.code)}</b><small class="${item.available === 0 ? "sold-out" : ""}">${item.available} available · ${money(item.fare)}</small></div>`).join("");
}
function renderTrainCard(train, index) {
  const count = train.classes.reduce((sum, item) => sum + item.available, 0);
  return `<article class="train-card" style="animation-delay:${index * 45}ms">
    <div class="train-title"><span class="train-icon" aria-hidden="true">↗</span><div class="train-name"><h4>${escapeHtml(train.name)}</h4><span>${escapeHtml(train.train_no)} · ${escapeHtml(formatDate(train.journey_date))}</span></div></div>
    <div><div class="train-route"><div class="route-time"><b>${escapeHtml(train.departure_time)}</b><small>${escapeHtml(train.from_name)}</small></div><span class="route-arrow" aria-hidden="true"></span><div class="route-time"><b>${escapeHtml(train.arrival_time)}</b><small>${escapeHtml(train.to_name)}</small></div></div><div class="travel-meta"><span>${train.distance_km} km · estimate</span><span>·</span><span>sample timings</span></div></div>
    <div class="class-list">${renderClassChips(train.classes)}</div>
    <div class="card-actions"><button class="book-button" type="button" data-book="${escapeHtml(train.train_no)}" ${count === 0 ? "disabled" : ""}>Book this train</button><button class="race-button" type="button" data-race="${escapeHtml(train.train_no)}" ${train.classes[0]?.available === 0 ? "disabled" : ""}>⇄ &nbsp; Race for one SL seat</button></div>
  </article>`;
}

async function searchTrains(showLoading = true, preservePanels = false) {
  const { from_code, to_code, journey_date } = currentSearch();
  if (!preservePanels) { byId("booking-panel").classList.add("hidden"); byId("race-panel").classList.add("hidden"); }
  setMessage("");
  if (!from_code || !to_code || !journey_date || from_code === to_code) { setMessage("Choose different boarding and destination stations, then select a journey date.", true); return; }
  if (showLoading) { byId("train-results").innerHTML = '<div class="empty-state">Checking schedules and seat availability…</div>'; byId("result-count").textContent = ""; }
  try {
    const params = new URLSearchParams({ from: from_code, to: to_code, date: journey_date });
    state.trains = await api(`/api/search?${params}`);
    byId("results-title").textContent = `${byId("from-station").selectedOptions[0]?.textContent} to ${byId("to-station").selectedOptions[0]?.textContent}`;
    byId("results-subtitle").textContent = `Services for ${formatDate(journey_date)}. Choose a train and seats to reserve.`;
    byId("result-count").textContent = `${state.trains.length} ${state.trains.length === 1 ? "SERVICE" : "SERVICES"}`;
    byId("train-results").innerHTML = state.trains.length ? state.trains.map(renderTrainCard).join("") : '<div class="empty-state">No service is configured for this station pair. Try Chennai Egmore to Madurai or Tiruchchirappalli.</div>';
  } catch (error) { setMessage(error.message, true); byId("train-results").innerHTML = ""; }
}

function selectedClass() { return state.selectedTrain?.classes.find((item) => item.code === byId("travel-class").value); }
function renderPassengerRows() {
  const count = Number(byId("passenger-count").value || 1);
  const info = selectedClass();
  const seats = info?.seats || [];
  byId("passenger-fields").innerHTML = Array.from({ length: count }, (_, index) => `<fieldset class="passenger-entry">
    <legend>Passenger ${index + 1}</legend>
    <label class="field"><span>FULL NAME</span><input class="passenger-name" name="full_name_${index}" type="text" minlength="2" maxlength="80" placeholder="e.g. Kavitha Raman" required></label>
    <label class="field"><span>PHONE (OPTIONAL)</span><input class="passenger-phone" name="phone_${index}" type="tel" inputmode="numeric" placeholder="7–15 digits"></label>
    <label class="field"><span>GENDER</span><select class="passenger-gender" name="gender_${index}" required><option value="PREFER_NOT_TO_SAY">Prefer not to say</option><option value="FEMALE">Female</option><option value="MALE">Male</option><option value="OTHER">Other</option></select></label>
    <label class="field"><span>SEAT</span><select class="passenger-seat" name="seat_${index}"><option value="">Auto assign</option>${seats.map((seat) => `<option value="${escapeHtml(seat)}">${escapeHtml(seat)}</option>`).join("")}</select></label>
  </fieldset>`).join("");
  byId("selected-fare").textContent = `${count} passenger${count === 1 ? "" : "s"} · ${money((info?.fare || 0) * count)}`;
}

function beginBooking(trainNo) {
  state.selectedTrain = state.trains.find((train) => train.train_no === trainNo);
  if (!state.selectedTrain) return;
  state.requestKey = crypto.randomUUID();
  const train = state.selectedTrain;
  byId("selected-service").innerHTML = `<div><strong>${escapeHtml(train.name)} · ${escapeHtml(train.train_no)}</strong><span>${escapeHtml(train.from_name)} → ${escapeHtml(train.to_name)} · ${escapeHtml(formatDate(train.journey_date))}</span></div><span class="selected-fare" id="selected-fare"></span>`;
  byId("travel-class").innerHTML = train.classes.map((item) => `<option value="${escapeHtml(item.code)}" ${item.available === 0 ? "disabled" : ""}>${escapeHtml(item.label)} · ${item.available} seats · ${money(item.fare)}</option>`).join("");
  const first = train.classes.find((item) => item.available > 0); if (first) byId("travel-class").value = first.code;
  renderPassengerRows();
  byId("booking-feedback").classList.add("hidden"); byId("booking-feedback").innerHTML = "";
  byId("booking-panel").classList.remove("hidden"); byId("booking-panel").scrollIntoView({ behavior: "smooth", block: "center" });
}

function ticketMarkup(ticket) {
  const genders = { FEMALE: "Female", MALE: "Male", OTHER: "Other", PREFER_NOT_TO_SAY: "Prefer not to say" };
  const passengers = ticket.passengers?.length ? ticket.passengers : [{ full_name: ticket.full_name, gender: ticket.gender, seat_code: ticket.seat_code }];
  return `<div class="ticket-result"><div class="ticket-top"><b>PNR &nbsp;${escapeHtml(ticket.pnr)}</b><span>${escapeHtml(ticket.status)}</span></div>
    <div class="ticket-grid"><div><small>Passengers &amp; seats</small><strong>${passengers.map((p) => `${escapeHtml(p.full_name)} · ${escapeHtml(genders[p.gender] || "Prefer not to say")} · ${escapeHtml(p.seat_code || "—")}`).join("<br>")}</strong></div>
      <div><small>Train</small><strong>${escapeHtml(ticket.train_no)} · ${escapeHtml(ticket.train_name)}</strong></div><div><small>Date</small><strong>${escapeHtml(formatDate(ticket.journey_date))}</strong></div>
      <div><small>Journey</small><strong>${escapeHtml(ticket.from_name)} → ${escapeHtml(ticket.to_name)}</strong></div><div><small>Class</small><strong>${escapeHtml(ticket.coach_class)}</strong></div><div><small>Total fare</small><strong>${money(ticket.fare)}</strong></div></div>
    ${ticket.status === "CONFIRMED" ? `<div class="ticket-actions"><button class="cancel-button" type="button" data-cancel="${escapeHtml(ticket.pnr)}">Cancel booking</button><button class="cancel-button" type="button" data-print="ticket">Print ticket</button></div>` : ""}</div>`;
}

async function submitBooking(event) {
  event.preventDefault();
  const train = state.selectedTrain; if (!train) return;
  const button = byId("confirm-booking"), feedback = byId("booking-feedback");
  const passengers = [...byId("passenger-fields").querySelectorAll(".passenger-entry")].map((row) => ({
    full_name: row.querySelector(".passenger-name").value,
    phone: row.querySelector(".passenger-phone").value,
    gender: row.querySelector(".passenger-gender").value,
  }));
  const seatCodes = [...byId("passenger-fields").querySelectorAll(".passenger-seat")].map((select) => select.value);
  const payload = { passengers, seat_codes: seatCodes, train_no: train.train_no, journey_date: train.journey_date,
    from_code: train.from_code, to_code: train.to_code, class_code: byId("travel-class").value, request_key: state.requestKey };
  button.disabled = true; feedback.className = "booking-feedback"; feedback.textContent = "Saving your booking to MySQL…"; feedback.classList.remove("hidden", "error");
  try {
    const ticket = await api("/api/book", { method: "POST", body: JSON.stringify(payload) });
    byId("lookup-pnr").value = ticket.pnr;
    feedback.className = "booking-feedback";
    feedback.innerHTML = `<b>Booking confirmed.</b> Your ticket is ready.<br>${ticketMarkup(ticket)}`;
    await searchTrains(false, true);
  } catch (error) { feedback.classList.add("error"); feedback.textContent = error.message; await searchTrains(false, true); }
  finally { button.disabled = false; }
}

async function runRace(trainNo, button) {
  const train = state.trains.find((item) => item.train_no === trainNo); if (!train) return;
  const panel = byId("race-panel"); panel.classList.remove("hidden"); byId("race-output").textContent = "Sending two booking requests for the same sleeper seat…"; byId("race-outcomes").innerHTML = "";
  panel.scrollIntoView({ behavior: "smooth", block: "center" }); button.disabled = true;
  try {
    const result = await api("/api/race", { method: "POST", body: JSON.stringify({ train_no: train.train_no, journey_date: train.journey_date, from_code: train.from_code, to_code: train.to_code, class_code: "SL" }) });
    byId("race-output").textContent = `${result.message} Contested seat: ${result.seat_code}.`;
    byId("race-outcomes").innerHTML = result.outcomes.map((outcome) => `<span class="race-outcome ${outcome.result.toLowerCase()}"><b>${escapeHtml(outcome.result)}</b> · ${escapeHtml(outcome.passenger)}${outcome.pnr ? ` · PNR ${escapeHtml(outcome.pnr)}` : ""}</span>`).join("");
    await searchTrains(false, true);
  } catch (error) { byId("race-output").textContent = error.message; }
  finally { button.disabled = false; }
}

async function lookupPnr(pnr, target = byId("lookup-feedback")) {
  target.classList.remove("hidden"); target.innerHTML = "Looking up the PNR…";
  try { target.innerHTML = ticketMarkup(await api(`/api/booking?${new URLSearchParams({ pnr })}`)); }
  catch (error) { target.textContent = error.message; }
}
async function cancelPnr(pnr, button) {
  if (!window.confirm(`Cancel booking ${pnr}?`)) return;
  button.disabled = true;
  try {
    const ticket = await api("/api/cancel", { method: "POST", body: JSON.stringify({ pnr }) });
    const feedback = button.closest(".booking-feedback, .lookup-feedback");
    if (feedback) feedback.innerHTML = `<b>Booking cancelled.</b><br>${ticketMarkup(ticket)}`;
    await searchTrains(false, true);
  } catch (error) { window.alert(error.message); button.disabled = false; }
}

function simulatorPayload(extra = {}) {
  return {
    train_no: byId("sim-train").value,
    journey_date: byId("sim-date").value,
    class_code: byId("sim-class").value,
    seat_code: byId("sim-seat").value.trim(),
    passenger_count: Number(byId("sim-passenger-count").value || 0),
    ...extra,
  };
}

async function loadSimulatorCatalog() {
  const catalog = await api("/api/simulations/catalog");
  byId("sim-train").innerHTML = catalog.trains.map((train) =>
    "<option value=\"" + escapeHtml(train.train_no) + "\">" +
    escapeHtml(train.train_no) + " · " + escapeHtml(train.name) + "</option>").join("");
  byId("sim-class").innerHTML = catalog.classes.map((item) =>
    "<option value=\"" + escapeHtml(item.code) + "\">" +
    escapeHtml(item.label) + " · " + escapeHtml(item.code) + "</option>").join("");
  byId("sim-date").min = localDate();
  byId("sim-date").max = localDate(120);
  byId("sim-date").value = localDate(1);
}

function resultPanel(target, title, status, body, isError = false) {
  target.classList.remove("hidden", "error");
  target.classList.toggle("error", isError);
  target.innerHTML = "<h3>" + escapeHtml(title) + " <span class=\"sim-status " +
    escapeHtml(String(status).toLowerCase()) + "\">" + escapeHtml(status) +
    "</span></h3>" + body;
}

function renderAcidResult(result) {
  const target = byId("acid-result");
  const before = JSON.stringify(result.before || {}, null, 2);
  const after = JSON.stringify(result.after || {}, null, 2);
  const operations = (result.operations || []).map((item) => "<li>" + escapeHtml(item) + "</li>").join("");
  const details = "<p>" + escapeHtml(result.result || "") + "</p>" +
    "<p><b>Simulation transaction ID:</b> " + escapeHtml(result.transaction_id || "") + "</p>" +
    (result.simulation_record_id ? "<p><b>MySQL simulator booking record ID:</b> " +
      escapeHtml(result.simulation_record_id) + "</p>" : "") +
    "<p><b>Service / date / seat:</b> " + escapeHtml(result.train || "") + " · " +
    escapeHtml(result.journey_date || "") + " · " + escapeHtml(result.seat_code || "") + "</p>" +
    "<ul>" + operations + "</ul><div class=\"sim-result-grid\">" +
    "<div class=\"sim-result-box\"><b>Before</b><pre>" + escapeHtml(before) + "</pre></div>" +
    "<div class=\"sim-result-box\"><b>After</b><pre>" + escapeHtml(after) + "</pre></div></div>" +
    "<p>Simulation-only rows: " + (result.simulation_only ? "yes" : "no") +
    " · Database confirmed: " + (result.database_confirmed ? "yes" : "no") + "</p>";
  resultPanel(target, "ACID " + (result.property || "simulation"), result.status || "RESULT",
    details, ["FAILED", "REJECTED"].includes(result.status));
}

async function runAcidSimulation(property, simulateFailure, button) {
  const buttons = [...byId("acid-actions").querySelectorAll("button")];
  buttons.forEach((item) => { item.disabled = true; });
  resultPanel(byId("acid-result"), "ACID " + property, "PROCESSING", "<p>Running real MySQL transaction…</p>");
  try {
    const payload = simulatorPayload({ property, simulate_failure: simulateFailure });
    renderAcidResult(await api("/api/simulations/acid", { method: "POST", body: JSON.stringify(payload) }));
    await refreshSimulationLogs();
  } catch (error) {
    resultPanel(byId("acid-result"), "ACID " + property, "FAILED", "<p>" + escapeHtml(error.message) + "</p>", true);
  } finally {
    buttons.forEach((item) => { item.disabled = false; });
    if (button) button.focus();
  }
}

function renderLockResult(result) {
  const users = (result.users || []).map((user) =>
    "<article class=\"sim-user\"><h4>" + escapeHtml(user.user) + "</h4>" +
    "<span class=\"sim-status " + escapeHtml(String(user.status).toLowerCase()) + "\">" +
    escapeHtml(user.status) + "</span><p><b>Transaction:</b> " +
    escapeHtml(user.transaction_id) + "</p><p><b>Lock / seat:</b> " +
    escapeHtml(result.mode) + " · " + escapeHtml(user.record_ref) + "</p><p><b>Wait:</b> " +
    Number(user.wait_ms || 0) + " ms · " + escapeHtml(user.result) + "</p></article>").join("");
  const deadlock = result.deadlock_detected
    ? "<p><b>Deadlock detected.</b> Victim: " + escapeHtml(result.victim || "MySQL-selected transaction") +
      ". Records: " + escapeHtml((result.locked_records || []).join(" ↔ ")) + ".</p>" : "";
  const body = "<p>" + escapeHtml(result.message || "") + "</p><p><b>Simulation ID:</b> " +
    escapeHtml(result.simulation_id || "") + " · <b>Seat:</b> " + escapeHtml(result.record_ref || "") +
    " · <b>Database:</b> MySQL InnoDB</p>" + deadlock +
    "<div class=\"sim-user-grid\">" + users + "</div>" +
    "<p>Only simulator-owned records and logs were written. Live seat assignments and bookings were not modified.</p>";
  resultPanel(byId("lock-result"), (result.mode || "Database") + " lock simulation",
    result.status || "COMPLETED", body, result.status === "PARTIAL");
}

async function runLockSimulation(mode, button) {
  const buttons = [...byId("lock-actions").querySelectorAll("button")];
  buttons.forEach((item) => { item.disabled = true; });
  resultPanel(byId("lock-result"), mode + " lock simulation", "PROCESSING", "<p>Opening independent MySQL connections…</p>");
  try {
    const result = await api("/api/simulations/locks", { method: "POST", body: JSON.stringify(simulatorPayload({ mode })) });
    renderLockResult(result);
    await refreshSimulationLogs();
  } catch (error) {
    resultPanel(byId("lock-result"), mode + " lock simulation", "FAILED", "<p>" + escapeHtml(error.message) + "</p>", true);
  } finally {
    buttons.forEach((item) => { item.disabled = false; });
    if (button) button.focus();
  }
}

function barRow(label, value, maximum, kind = "") {
  const width = maximum > 0 ? Math.max(0, Math.min(100, Math.round((value / maximum) * 100))) : 0;
  return "<div class=\"sim-bar-row\"><span>" + escapeHtml(label) +
    "</span><div class=\"sim-bar-track\"><div class=\"sim-bar " + kind +
    "\" style=\"width:" + width + "%\"></div></div><b>" + Number(value || 0) + "</b></div>";
}

async function refreshSimulationLogs() {
  const data = await api("/api/simulations/logs");
  const s = data.summary || {};
  const cards = [
    ["Total transactions", s.total], ["Successful", s.successful],
    ["Failed / blocked", s.failed], ["Committed", s.committed],
    ["Rolled back", s.rolled_back], ["Lock acquisitions", s.lock_acquisitions],
    ["Lock waits", s.lock_waits], ["Deadlocks", s.deadlocks],
  ];
  byId("sim-summary").innerHTML = cards.map(([label, value]) =>
    "<article class=\"sim-stat\"><small>" + escapeHtml(label) + "</small><b>" +
    Number(value || 0) + "</b></article>").join("");
  const commitMax = Math.max(1, s.committed || 0, s.rolled_back || 0);
  const raceMax = Math.max(1, s.race_winners || 0, s.race_blocked || 0);
  const lockMax = Math.max(1, s.lock_acquisitions || 0, s.lock_waits || 0, s.deadlocks || 0);
  const timingMax = Math.max(1, s.avg_lock_acquire_ms || 0, s.avg_lock_wait_ms || 0);
  byId("sim-charts").innerHTML =
    "<article class=\"sim-chart\"><h3>COMMIT vs ROLLBACK</h3>" +
    barRow("COMMIT", s.committed, commitMax) + barRow("ROLLBACK", s.rolled_back, commitMax, "rollback") + "</article>" +
    "<article class=\"sim-chart\"><h3>Simulated booking race</h3>" +
    barRow("Successful", s.race_winners, raceMax) + barRow("Blocked", s.race_blocked, raceMax, "failed") + "</article>" +
    "<article class=\"sim-chart\"><h3>Lock activity</h3>" +
    barRow("Acquired", s.lock_acquisitions, lockMax) + barRow("Waited", s.lock_waits, lockMax, "waiting") +
    barRow("Deadlock", s.deadlocks, lockMax, "deadlock") + "</article>" +
    "<article class=\"sim-chart\"><h3>Average lock timing (ms)</h3>" +
    barRow("Acquisition", s.avg_lock_acquire_ms, timingMax) +
    barRow("Wait", s.avg_lock_wait_ms, timingMax, "waiting") + "</article>";
  const rows = data.logs || [];
  byId("sim-log-rows").innerHTML = rows.length ? rows.map((row) =>
    "<tr><td title=\"" + escapeHtml(row.transaction_id) + "\">" +
    escapeHtml(String(row.transaction_id).slice(0, 12)) + "</td><td>" +
    escapeHtml(row.user_label) + "</td><td>" + escapeHtml(row.operation) + "</td><td>" +
    escapeHtml(row.lock_type) + "</td><td><span class=\"sim-status " +
    escapeHtml(String(row.status).toLowerCase()) + "\">" + escapeHtml(row.status) +
    "</span></td><td>" + escapeHtml(row.result) + "<br><small>" +
    escapeHtml(row.created_at || "") + "</small></td></tr>").join("")
    : "<tr><td colspan=\"6\">No simulator transactions yet.</td></tr>";
}

async function resetSimulationData() {
  if (!window.confirm("Clear only ACID simulator records and transaction logs? Railway bookings and passengers will not be touched.")) return;
  try {
    const result = await api("/api/simulations/reset", { method: "POST", body: JSON.stringify({}) });
    byId("acid-result").classList.remove("hidden", "error");
    byId("acid-result").innerHTML = "<h3>Simulation data reset <span class=\"sim-status committed\">DONE</span></h3><p>Deleted only simulator table rows: " +
      escapeHtml(JSON.stringify(result.deleted)) + ". Real bookings and passenger records were not changed.</p>";
    byId("lock-result").classList.add("hidden");
    await refreshSimulationLogs();
  } catch (error) {
    resultPanel(byId("acid-result"), "Simulation data reset", "FAILED", "<p>" + escapeHtml(error.message) + "</p>", true);
  }
}

byId("search-form").addEventListener("submit", (event) => { event.preventDefault(); searchTrains(); });
byId("swap-stations").addEventListener("click", () => { const a = byId("from-station"), b = byId("to-station"), old = a.value; a.value = b.value; b.value = old; });
byId("train-results").addEventListener("click", (event) => { const book = event.target.closest("[data-book]"); if (book) beginBooking(book.dataset.book); const race = event.target.closest("[data-race]"); if (race) runRace(race.dataset.race, race); });
byId("travel-class").addEventListener("change", renderPassengerRows);
byId("passenger-count").addEventListener("change", renderPassengerRows);
byId("passenger-fields").addEventListener("change", (event) => {
  if (!event.target.matches(".passenger-seat")) return;
  const chosen = [...byId("passenger-fields").querySelectorAll(".passenger-seat")].map((select) => select.value).filter(Boolean);
  for (const select of byId("passenger-fields").querySelectorAll(".passenger-seat")) {
    for (const option of select.options) if (option.value) option.disabled = chosen.includes(option.value) && select.value !== option.value;
  }
});
byId("booking-form").addEventListener("submit", submitBooking);
byId("close-booking").addEventListener("click", () => byId("booking-panel").classList.add("hidden"));
byId("close-race").addEventListener("click", () => byId("race-panel").classList.add("hidden"));
byId("lookup-form").addEventListener("submit", (event) => { event.preventDefault(); lookupPnr(byId("lookup-pnr").value.trim()); });
byId("login-form").addEventListener("submit",async event=>{event.preventDefault();try{await api("/api/auth/login",{method:"POST",body:JSON.stringify(formObject(event.currentTarget))});event.currentTarget.reset();accountMessage("");await loadAccount();}catch(e){accountMessage(e.message,true);}});
byId("register-form").addEventListener("submit",async event=>{event.preventDefault();try{await api("/api/auth/register",{method:"POST",body:JSON.stringify(formObject(event.currentTarget))});event.currentTarget.reset();accountMessage("");await loadAccount();}catch(e){accountMessage(e.message,true);}});
byId("account-logout").addEventListener("click",async()=>{await api("/api/auth/logout",{method:"POST",body:"{}"});await loadAccount();});
byId("account-nav").addEventListener("click",async event=>{if(!byId("account-dashboard").classList.contains("hidden")){event.preventDefault();await api("/api/auth/logout",{method:"POST",body:"{}"});await loadAccount();}});
byId("acid-actions").addEventListener("click", (event) => {
  const button = event.target.closest("[data-acid]");
  if (button) runAcidSimulation(button.dataset.acid, button.dataset.failure === "true", button);
});
byId("lock-actions").addEventListener("click", (event) => {
  const button = event.target.closest("[data-lock]");
  if (button) runLockSimulation(button.dataset.lock, button);
});
byId("reset-simulations").addEventListener("click", resetSimulationData);
document.addEventListener("click", (event) => {
  const cancel = event.target.closest("[data-cancel]"); if (cancel) cancelPnr(cancel.dataset.cancel, cancel);
  if (event.target.closest("[data-print]")) window.print();
});

async function start() {
  try {
    await loadStations();
    await api("/api/health");
    await loadAccount();
    setDatabaseStatus("online", "MySQL connected");
    await loadSimulatorCatalog();
    await refreshSimulationLogs();
    await searchTrains();
  } catch (error) { setDatabaseStatus("offline", "Database unavailable"); setMessage(`Could not connect to the local database. Start the server with .\\run-project.ps1. ${error.message}`, true); }
}
start();
