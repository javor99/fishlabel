// Password-only sign in. The server decides which account the password belongs to.
const form = document.getElementById("f"), pw = document.getElementById("pw"), go = document.getElementById("go"), msg = document.getElementById("msg");
let wait = 0, timer = null;

function showWait(seconds) {
  wait = seconds; clearInterval(timer);
  const tick = () => {
    if (wait <= 0) { clearInterval(timer); msg.textContent = ""; go.disabled = false; pw.disabled = false; pw.focus(); return; }
    const m = Math.floor(wait / 60), s = wait % 60;
    msg.textContent = `Too many wrong passwords. Try again in ${m ? `${m} min ` : ""}${s} s.`; wait--;
  };
  go.disabled = pw.disabled = true; tick(); timer = setInterval(tick, 1000);
}

form.addEventListener("submit", async e => {
  e.preventDefault(); msg.textContent = ""; go.disabled = true;
  try {
    const r = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ password: pw.value }) });
    const d = await r.json().catch(() => ({}));
    if (r.ok) { location.href = "/"; return; }
    if (r.status === 429) { showWait(d.retry_after || 60); return; }
    msg.textContent = r.status === 401 ? "That password isn't right." : (d.detail || "Something went wrong. Please try again.");
    form.classList.remove("shake"); void form.offsetWidth; form.classList.add("shake"); pw.select();
  } catch { msg.textContent = "Can't reach the server. Check your connection."; }
  go.disabled = false;
});
