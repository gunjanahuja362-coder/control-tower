"use strict";
// The key sits after "#", so it is never sent in a URL, logged by a server, or passed on as a referrer.
(async () => {
  const key = location.hash.slice(1);
  history.replaceState(null, "", "/open");
  try {
    const res = await fetch("/api/open", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key }) });
    if (res.ok) { location.replace("/live"); return; }
    document.getElementById("msg").textContent = (await res.json()).error;
  } catch (e) { document.getElementById("msg").textContent = "The app did not answer. Wait a minute and open the link again."; }
})();
