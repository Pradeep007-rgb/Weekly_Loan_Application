const API = (() => {
  async function request(path, options) {
    const config = options || {};
    const response = await fetch(path, {
      method: config.method || "GET",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": (Session.get() || {}).csrf_token || "",
        ...(config.headers || {}),
      },
      body: config.body === undefined ? undefined : JSON.stringify(config.body),
      cache: "no-store",
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      if (response.status === 401 && !path.includes("/login")) {
        Session.clear();
        location.replace("login.html");
      }
      throw new Error(payload.error || "The request could not be completed.");
    }
    return payload;
  }
  const json = (method, body) => ({ method, body });
  return {
    login: (email, password) => request("/api/login", json("POST", { email, password })),
    signup: (name, email, password) => request("/api/signup", json("POST", { name, email, password })),
    logout: () => request("/api/logout", json("POST", {})),
    me: () => request("/api/me"),
    dashboard: () => request("/api/dashboard"),
    customers: (query) => request("/api/customers" + (query ? "?q=" + encodeURIComponent(query) : "")),
    customer: (id) => request("/api/customers/" + id),
    staff: () => request("/api/staff"),
    saveCustomer: (data, id) => request(id ? "/api/customers/" + id : "/api/customers", json(id ? "PUT" : "POST", data)),
    deleteCustomer: (id) => request("/api/customers/" + id, json("DELETE", {})),
    loans: (query) => request("/api/loans" + (query ? "?q=" + encodeURIComponent(query) : "")),
    loan: (id) => request("/api/loans/" + id),
    createLoan: (data) => request("/api/loans", json("POST", data)),
    saveLoan: (id, data) => request("/api/loans/" + id, json("PUT", data)),
    deleteLoan: (id) => request("/api/loans/" + id, json("DELETE", {})),
    installments: (query) => request("/api/installments" + (query ? "?" + new URLSearchParams(query) : "")),
    recordPayment: (data) => request("/api/payments", json("POST", data)),
    correctPayment: (id, data) => request("/api/payments/" + id, json("PUT", data)),
    assessLateCharge: (id) => request("/api/installments/" + id + "/late-charge", json("POST", {})),
    cancelAccruedInterest: (id) => request("/api/installments/" + id + "/cancel-accrued-interest", json("POST", {})),
    payments: () => request("/api/payments"),
    reports: () => request("/api/reports"),
  };
})();

const Session = {
  get: () => {
    try { return JSON.parse(sessionStorage.getItem("wl_user") || "null"); }
    catch { return null; }
  },
  set: (user) => sessionStorage.setItem("wl_user", JSON.stringify(user)),
  clear: () => sessionStorage.removeItem("wl_user"),
};
