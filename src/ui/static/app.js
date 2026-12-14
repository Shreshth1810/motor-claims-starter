// Shell behaviour: role picker, workspace tabs, mock console controls. Plain JavaScript, no build step.
(function () {
  async function postJSON(url, body) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || res.statusText);
    return data;
  }

  // Role picker: switch role, then go to the new role's home page.
  const picker = document.getElementById("role-picker");
  if (picker) {
    picker.addEventListener("change", async () => {
      try {
        const data = await postJSON("/api/session/role", { role: picker.value });
        window.location.href = data.home;
      } catch (err) {
        alert("Could not switch role: " + err.message);
      }
    });
  }

  // Workspace tabs.
  document.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((t) => {
        t.classList.remove("active");
        t.setAttribute("aria-selected", "false");
      });
      document.querySelectorAll(".tab-body").forEach((b) => b.classList.add("hidden"));
      tab.classList.add("active");
      tab.setAttribute("aria-selected", "true");
      document.getElementById(tab.dataset.tab).classList.remove("hidden");
    });
  });

  // Mock console: force the next bank outcome.
  const save = document.getElementById("bank-outcome-save");
  if (save) {
    save.addEventListener("click", async () => {
      const msg = document.getElementById("bank-outcome-msg");
      const outcome = document.getElementById("bank-outcome").value;
      try {
        await postJSON("/api/mock/bank/next-outcome", { outcome });
        msg.textContent = "Next payment will be: " + outcome + ".";
      } catch (err) {
        msg.textContent = "Could not set outcome: " + err.message;
      }
    });
  }
})();
