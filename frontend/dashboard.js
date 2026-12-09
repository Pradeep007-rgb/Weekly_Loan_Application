const $ = (id) => document.getElementById(id);
const root = $("viewRoot");
const money = (value) => "₹" + Number(value || 0).toLocaleString("en-IN", { minimumFractionDigits: 0, maximumFractionDigits: 2 });
const esc = (value) => String(value == null ? "" : value).replace(/[&<>"']/g, (char) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[char]));
const initials = (name) => String(name || "?").trim().split(/\s+/).slice(0, 2).map((part) => part[0] || "").join("").toUpperCase();
const parseDateOnly = (value) => {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(value || ""));
  return match ? new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3])) : null;
};
const dateLabel = (value, options) => {
  const parsed = parseDateOnly(value);
  return parsed ? parsed.toLocaleDateString("en-IN", options || { day: "numeric", month: "short", year: "numeric" }) : "—";
};
const paymentWeekLabel = (weeks, fallback) => {
  const covered = Array.isArray(weeks) && weeks.length ? weeks : [fallback];
  return (covered.length === 1 ? "Week " : "Weeks ") + covered.join(", ");
};
const localDateISO = (value) => value.getFullYear() + "-" + String(value.getMonth() + 1).padStart(2, "0") + "-" + String(value.getDate()).padStart(2, "0");
const statusClass = (status) => "status-" + String(status || "").toLowerCase().replace(/\s+/g, "-");
const toast = (message, error) => {
  const node = $("toast");
  node.textContent = message;
  node.className = "toast show" + (error ? " error" : "");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { node.className = "toast"; }, 2800);
};
const modal = (content) => {
  $("modalCard").innerHTML = content;
  $("modalBackdrop").classList.add("open");
  $("modalBackdrop").setAttribute("aria-hidden", "false");
};
const closeModal = () => {
  $("modalBackdrop").classList.remove("open");
  $("modalBackdrop").setAttribute("aria-hidden", "true");
};
const pageNames = { overview: "Overview", customers: "Customers", loans: "Loans", collections: "Collections", reports: "Reports" };
let currentPage = "overview";
let customerCache = [];
let installmentCache = [];
let paymentCache = [];
let searchTimer;
let collectionQuery = "";
const pageState = { customers: 1, loans: 1, installments: 1, payments: 1 };
const PAGE_SIZE = 8;

function pageData(items, key) {
  const pages = Math.max(1, Math.ceil(items.length / PAGE_SIZE));
  pageState[key] = Math.min(Math.max(1, pageState[key]), pages);
  const start = (pageState[key] - 1) * PAGE_SIZE;
  return { items: items.slice(start, start + PAGE_SIZE), start, end: Math.min(start + PAGE_SIZE, items.length), pages };
}
function paginationMarkup(key, total, page) {
  const controls = [];
  for (let number = Math.max(1, pageState[key] - 2); number <= Math.min(page.pages, pageState[key] + 2); number++) {
    controls.push(`<button class="${number === pageState[key] ? "selected" : ""}" data-page-key="${key}" data-page="${number}">${number}</button>`);
  }
  return `<div class="pagination"><span>Showing ${total ? page.start + 1 : 0}–${page.end} of ${total}</span><div class="page-buttons"><button data-page-key="${key}" data-page="${Math.max(1,pageState[key]-1)}" ${pageState[key]===1?"disabled":""}>‹</button>${controls.join("")}<button data-page-key="${key}" data-page="${Math.min(page.pages,pageState[key]+1)}" ${pageState[key]===page.pages?"disabled":""}>›</button></div></div>`;
}

async function initialize() {
  try {
    const user = await API.me();
    Session.set(user);
    $("profileName").textContent = user.name;
    $("profileRole").textContent = user.role === "admin" ? "Administrator" : "Staff account";
    $("todayLabel").textContent = new Date().toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short", year: "numeric" });
    document.querySelectorAll(".nav-item[data-page]").forEach((button) => {
      if (user.role === "staff" && (button.dataset.page === "reports")) button.hidden = true;
      button.addEventListener("click", () => navigate(button.dataset.page));
    });
    $("logout").addEventListener("click", logout);
    $("menuToggle").addEventListener("click", () => $("sidebar").classList.toggle("open"));
    $("notificationButton").addEventListener("click", () => {
      navigate("collections");
      setTimeout(() => {
        const status = $("statusFilter");
        if (status) { status.value = "Overdue"; status.dispatchEvent(new Event("change")); }
      }, 0);
    });
    await navigate("overview");
  } catch (error) {
    if (error.message) toast(error.message, true);
  }
}

async function logout() {
  try { await API.logout(); } catch (error) { console.error(error); }
  Session.clear();
  location.replace("login.html");
}

async function navigate(page) {
  currentPage = pageNames[page] ? page : "overview";
  $("pageCrumb").textContent = pageNames[currentPage];
  document.querySelectorAll(".nav-item").forEach((button) => button.classList.toggle("active", button.dataset.page === currentPage));
  $("sidebar").classList.remove("open");
  root.innerHTML = '<div class="loading-state">Loading your workspace…</div>';
  try {
    if (currentPage === "overview") await renderOverview();
    if (currentPage === "customers") await renderCustomers();
    if (currentPage === "loans") await renderLoans();
    if (currentPage === "collections") await renderCollections();
    if (currentPage === "reports") await renderReports();
  } catch (error) {
    root.innerHTML = `<div class="panel empty-state">Unable to load this section. ${esc(error.message)}</div>`;
  }
}

function pageHeader(title, subtitle, action) {
  return `<div class="page-head"><div><div class="eyebrow">WEEKLY LOAN OPERATIONS</div><h1>${title}</h1><p>${subtitle}</p></div>${action || ""}</div>`;
}
function metric(title, value, caption, icon) {
  return `<article class="metric-card"><div class="metric-top"><span class="metric-title">${title}</span><span class="metric-icon">${icon}</span></div><div class="metric-value">${value}</div><div class="metric-caption">${caption}</div></article>`;
}
function customerCell(name, code) {
  return `<div class="customer-cell"><span class="customer-avatar">${esc(initials(name))}</span><span><b>${esc(name)}</b><small>${esc(code || "")}</small></span></div>`;
}
function renderMonthlyChart(monthly, weeklyView) {
  const last = [];
  const current = new Date();
  if (weeklyView) {
    const monday = new Date(current);
    monday.setHours(0,0,0,0);
    monday.setDate(monday.getDate() - ((monday.getDay() + 6) % 7));
    for (let i = 7; i >= 0; i--) {
      const d = new Date(monday);
      d.setDate(monday.getDate() - i * 7);
      const key = localDateISO(d);
      const found = monthly.find((item) => item.period === key);
      last.push({ label: d.toLocaleDateString("en", { day: "numeric", month: "short" }), total: Number(found ? found.total : 0) });
    }
  } else {
    for (let i = 5; i >= 0; i--) {
      const d = new Date(current.getFullYear(), current.getMonth() - i, 1);
      const key = d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0");
      const found = monthly.find((item) => item.period === key);
      last.push({ label: d.toLocaleDateString("en", { month: "short" }), total: Number(found ? found.total : 0) });
    }
  }
  const max = Math.max(100, ...last.map((item) => item.total));
  const points = last.map((item, index) => {
    const x = 45 + index * (590 / Math.max(1, last.length - 1));
    const y = 160 - item.total / max * 125;
    return { x, y, label: item.label, total: item.total };
  });
  const path = points.map((point, index) => `${index ? "L" : "M"}${point.x},${point.y}`).join(" ");
  const area = `${path} L${points[points.length - 1].x},170 L${points[0].x},170 Z`;
  const labels = points.map((point) => `<text class="chart-label" x="${point.x}" y="190" text-anchor="middle">${point.label}</text>`).join("");
  const dots = points.map((point) => `<circle class="chart-point" cx="${point.x}" cy="${point.y}" r="3.5"><title>${point.label}: ${money(point.total)}</title></circle>`).join("");
  const grid = [35, 75, 115, 155].map((y) => `<line class="chart-grid" x1="30" x2="635" y1="${y}" y2="${y}"/>`).join("");
  const chartLabel = weeklyView ? "Weekly collections over the last eight weeks" : "Monthly collections over the last six months";
  return `<svg class="chart-svg" viewBox="0 0 660 200" role="img" aria-label="${chartLabel}"><defs><linearGradient id="chartGradient" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#397cf6" stop-opacity=".17"/><stop offset="1" stop-color="#397cf6" stop-opacity="0"/></linearGradient></defs>${grid}<path class="chart-fill" d="${area}"/><path class="chart-line" d="${path}"/>${dots}${labels}</svg>`;
}

async function renderOverview() {
  const data = await API.dashboard();
  $("customerCount").textContent = data.customers;
  const maxLoan = Math.max(1, ...data.loan_status.map((item) => item.count));
  const active = data.loan_status.find((item) => item.status === "Active");
  const complete = data.loan_status.find((item) => item.status === "Completed");
  const activeCount = active ? active.count : 0;
  const completedCount = complete ? complete.count : 0;
  const otherCount = Math.max(0, data.loans - activeCount - completedCount);
  root.innerHTML = `${pageHeader(`Good morning, ${esc((Session.get() || {}).name || "there")}`, "Here’s the latest view of your weekly loan portfolio.",
    `<div class="page-actions"><button class="button" data-action="go-collections">＋ Record collection</button>${(Session.get() || {}).role === "admin" ? '<button class="button button-primary" data-action="new-loan">＋ Create loan</button>' : ""}</div>`)}
    <section class="metrics-grid">
      ${metric("TOTAL CUSTOMERS", data.customers, "Registered in your workspace", "♙")}
      ${metric("TOTAL LOANS", data.loans, `${activeCount} currently active`, "▤")}
      ${metric("TOTAL LOAN AMOUNT", money(data.principal), "Principal issued", "₹")}
      ${metric("TOTAL AMOUNT COLLECTED", money(data.collected), "Recorded payments to date", "↗")}
      ${metric("TOTAL OUTSTANDING", money(data.outstanding), "Across unpaid installments", "◷")}
      ${metric("THIS WEEK'S COLLECTIONS", money(data.week_collected), "Payments recorded this week", "⌁")}
      ${metric("PENDING PAYMENTS", data.pending, "Upcoming or partially paid", "◌")}
      ${metric("OVERDUE PAYMENTS", data.overdue, "Past-due installments", "⚑")}
    </section>
    <section class="secondary-grid">
      <article class="panel"><div class="panel-head"><div><h2 class="panel-title">Collection performance</h2><div class="panel-subtitle" id="collectionChartSubtitle">Monthly collections · last six months</div></div><select class="period-select" id="collectionPeriod"><option value="monthly">Monthly</option><option value="weekly">Weekly</option></select></div><div class="chart-area" id="collectionChart">${renderMonthlyChart(data.monthly,false)}</div></article>
      <article class="panel"><div class="panel-head"><div><h2 class="panel-title">Loan portfolio</h2><div class="panel-subtitle">Current status distribution</div></div><button class="text-link" data-action="go-loans">View loans →</button></div>
        <div class="distribution"><div class="donut-chart"><div class="donut-center"><b>${data.loans}</b><small>total loans</small></div></div><div class="legend-list">
          <div class="legend-row"><i class="legend-swatch" style="background:#397cf6"></i>Active <b>${activeCount}</b></div>
          <div class="legend-row"><i class="legend-swatch" style="background:#54c7a0"></i>Completed <b>${completedCount}</b></div>
          <div class="legend-row"><i class="legend-swatch" style="background:#f0b75e"></i>Other <b>${otherCount}</b></div>
        </div></div></article>
    </section>
    <section class="bottom-grid">
      <article class="table-card"><div class="table-header"><div><div class="table-title">Recent collections</div><div class="table-caption">Latest payment activity</div></div><button class="text-link" data-action="go-collections">Payment history →</button></div>
        <div class="table-scroll"><table><thead><tr><th>Customer</th><th>Loan / weeks covered</th><th>Date</th><th>Amount</th><th>Reference</th></tr></thead><tbody>${data.recent.length ? data.recent.map((p) => `<tr><td>${customerCell(p.full_name,p.customer_code)}</td><td><b>${esc(p.loan_code)}</b><small style="display:block;color:#9aa5b3;margin-top:3px">${paymentWeekLabel(p.covered_weeks,p.installment_number)}</small></td><td>${dateLabel(p.payment_date)}</td><td><b>${money(p.amount)}</b></td><td>${esc(p.transaction_reference || "—")}</td></tr>`).join("") : '<tr><td colspan="5"><div class="empty-state">No payments have been recorded yet.</div></td></tr>'}</tbody></table></div></article>
      <article class="panel"><div class="panel-head"><div><h2 class="panel-title">Next collections</h2><div class="panel-subtitle">Upcoming unpaid installments</div></div><button class="text-link" data-action="go-collections">View all →</button></div><div class="schedule-list">${data.upcoming.length ? data.upcoming.map((p) => `<div class="schedule-row"><div class="schedule-left"><div class="schedule-day"><b>${dateLabel(p.due_date,{day:"numeric"})}</b>${dateLabel(p.due_date,{month:"short"})}</div><div><b>${esc(p.full_name)}</b><small>${esc(p.loan_code)} · week ${p.installment_number}</small></div></div><div class="schedule-amount">${money(p.amount_due)}<small class="${statusClass(p.status)}">${esc(p.status)}</small></div></div>`).join("") : '<div class="empty-state">All installments are up to date.</div>'}</div></article>
    </section>`;
  $("collectionPeriod").addEventListener("change", (event) => {
    const weeklyView = event.target.value === "weekly";
    $("collectionChartSubtitle").textContent = weeklyView ? "Weekly collections · last eight weeks" : "Monthly collections · last six months";
    $("collectionChart").innerHTML = renderMonthlyChart(weeklyView ? data.weekly : data.monthly, weeklyView);
  });
}

async function renderCustomers(query) {
  const admin = (Session.get() || {}).role === "admin";
  customerCache = await API.customers(query || "");
  const page = pageData(customerCache, "customers");
  $("customerCount").textContent = customerCache.length;
  root.innerHTML = `${pageHeader("Customers", "Manage customer profiles and view their loan history.", `<div class="page-actions">${admin ? '<button class="button button-primary" data-action="add-customer">＋ Add customer</button>' : ""}</div>`)}
    <section class="table-card"><div class="table-header"><div><div class="table-title">Customer directory</div><div class="table-caption">${customerCache.length} customers found</div></div><div class="toolbar"><label class="search-wrap"><input class="search-input" id="customerSearch" placeholder="Search name, ID or mobile…" value="${esc(query || "")}"></label></div></div>
      <div class="table-scroll"><table><thead><tr><th>Customer</th><th>Mobile</th><th>Registration</th><th>Loans</th><th>Status</th><th>Actions</th></tr></thead><tbody>
      ${customerCache.length ? page.items.map((c) => `<tr><td>${customerCell(c.full_name,c.customer_code)}</td><td>${esc(c.mobile)}</td><td>${dateLabel(c.registration_date)}</td><td>${c.loan_count || 0}</td><td><span class="status-pill ${statusClass(c.status)}">${esc(c.status)}</span></td><td><div class="row-actions"><button class="link-action" data-action="view-customer" data-id="${c.id}">View</button>${admin ? `<button class="link-action" data-action="edit-customer" data-id="${c.id}">Edit</button><button class="link-action" data-action="delete-customer" data-id="${c.id}">Delete</button>` : ""}</div></td></tr>`).join("") : '<tr><td colspan="6"><div class="empty-state">No matching customers found.</div></td></tr>'}
      </tbody></table></div>${paginationMarkup("customers",customerCache.length,page)}</section>`;
  $("customerSearch").addEventListener("input", (event) => {
    clearTimeout(searchTimer);
    const value = event.target.value;
    searchTimer = setTimeout(() => { pageState.customers = 1; renderCustomers(value); }, 250);
  });
}

async function renderLoans(query) {
  const admin = (Session.get() || {}).role === "admin";
  const loans = await API.loans(query || "");
  const page = pageData(loans, "loans");
  root.innerHTML = `${pageHeader("Loans", "Create and track repayment plans with transparent weekly schedules.", `<div class="page-actions">${admin ? '<button class="button button-primary" data-action="new-loan">＋ Create loan</button>' : ""}</div>`)}
    <section class="table-card"><div class="table-header"><div><div class="table-title">Loan register</div><div class="table-caption">${loans.length} loan records</div></div><div class="toolbar"><label class="search-wrap"><input class="search-input" id="loanSearch" placeholder="Search loan or customer…" value="${esc(query || "")}"></label></div></div>
      <div class="table-scroll"><table><thead><tr><th>Loan ID</th><th>Customer</th><th>Principal</th><th>Repayment</th><th>Weekly</th><th>Progress</th><th>Start date</th><th>End date</th><th>Status</th><th>Actions</th></tr></thead><tbody>
      ${loans.length ? page.items.map((l) => {
        const progress = l.weeks ? Math.round((l.paid_weeks / l.weeks) * 100) : 0;
        return `<tr><td><b>${esc(l.loan_code)}</b></td><td>${customerCell(l.full_name,l.customer_code)}</td><td>${money(l.principal)}</td><td>${money(l.total_repayment)}</td><td>${money(l.weekly_installment)}</td><td><div class="loan-progress"><span style="width:${progress}%"></span></div><small>${l.paid_weeks}/${l.weeks} weeks</small></td><td>${dateLabel(l.start_date)}</td><td>${dateLabel(l.end_date)}</td><td><span class="status-pill ${statusClass(l.status)}">${esc(l.status)}</span></td><td><div class="row-actions"><button class="link-action" data-action="view-loan" data-id="${l.id}">Details</button>${admin && !Number(l.paid_weeks) ? `<button class="link-action" data-action="edit-loan" data-id="${l.id}">Edit</button>` : ""}${admin ? `<button class="link-action" data-action="delete-loan" data-id="${l.id}">Delete</button>` : ""}</div></td></tr>`;
      }).join("") : '<tr><td colspan="10"><div class="empty-state">No loans match your search.</div></td></tr>'}
      </tbody></table></div>${paginationMarkup("loans",loans.length,page)}</section>`;
  $("loanSearch").addEventListener("input", (event) => {
    clearTimeout(searchTimer);
    const value = event.target.value;
    searchTimer = setTimeout(() => { pageState.loans = 1; renderLoans(value); }, 250);
  });
}

async function renderCollections(statusFilter) {
  const admin = (Session.get() || {}).role === "admin";
  const selected = statusFilter || "";
  const [installments, payments] = await Promise.all([API.installments(selected ? { status: selected } : {}), API.payments()]);
  installmentCache = installments;
  paymentCache = payments;
  const visibleInstallments = installments.filter((i) => (i.full_name + i.loan_code + i.customer_code).toLowerCase().includes(collectionQuery));
  const installmentPage = pageData(visibleInstallments, "installments");
  const paymentPage = pageData(payments, "payments");
  root.innerHTML = `${pageHeader("Collections", "Record installments, review payment history and manage missed payments.", "")}
    <section class="table-card"><div class="table-header"><div><div class="table-title">Weekly payment schedule</div><div class="table-caption">${installments.length} installments · overdue items are highlighted</div></div>
      <div class="toolbar"><label class="search-wrap"><input class="search-input" id="collectionSearch" placeholder="Search customer or loan…" value="${esc(collectionQuery)}"></label><select class="filter-select" id="statusFilter"><option value="">All statuses</option><option>Pending</option><option>Partially Paid</option><option>Overdue</option><option>Paid</option></select></div></div>
      <div class="table-scroll"><table><thead><tr><th>Customer</th><th>Loan / week</th><th>Due date</th><th>Installment</th><th>Paid</th><th>Balance</th><th>Status</th><th>Actions</th></tr></thead><tbody id="installmentRows">${installmentRows(installmentPage.items, admin)}</tbody></table></div>
      ${paginationMarkup("installments",visibleInstallments.length,installmentPage)}</section>
    <section class="table-card" style="margin-top:15px"><div class="table-header"><div><div class="table-title">Payment history</div><div class="table-caption">Recorded transactions and receipt references</div></div><button class="text-link" data-action="download-payments">Export CSV ↓</button></div>
      <div class="table-scroll"><table><thead><tr><th>Receipt</th><th>Customer</th><th>Loan / week</th><th>Payment date</th><th>Amount</th><th>Reference</th><th>Action</th></tr></thead><tbody>${paymentRows(paymentPage.items, admin)}</tbody></table></div>
      ${paginationMarkup("payments",payments.length,paymentPage)}</section>`;
  $("statusFilter").value = selected;
  $("statusFilter").addEventListener("change", (event) => renderCollections(event.target.value));
  $("collectionSearch").addEventListener("input", (event) => {
    collectionQuery = event.target.value.toLowerCase();
    pageState.installments = 1;
    const filtered = installments.filter((i) => (i.full_name + i.loan_code + i.customer_code).toLowerCase().includes(collectionQuery));
    const page = pageData(filtered, "installments");
    $("installmentRows").innerHTML = installmentRows(page.items, admin);
    $("installmentRows").closest("table").parentElement.nextElementSibling.outerHTML = paginationMarkup("installments",filtered.length,page);
  });
}

function installmentRows(items, admin) {
  if (!items.length) return '<tr><td colspan="8"><div class="empty-state">No installments found for this filter.</div></td></tr>';
  return items.map((i) => `<tr><td>${customerCell(i.full_name,i.customer_code)}</td><td><b>${esc(i.loan_code)}</b><small style="display:block;color:#9aa5b3;margin-top:3px">Week ${i.installment_number}</small></td><td>${dateLabel(i.due_date)}</td><td>${money(i.principal_due+i.interest_due+i.accrued_interest_due-i.accrued_interest_waived+i.late_fee)}</td><td>${money(i.amount_paid)}</td><td><b>${money(i.balance)}</b></td><td><span class="status-pill ${statusClass(i.status)}">${esc(i.status)}</span></td><td><div class="row-actions">${i.status !== "Paid" ? `<button class="link-action" data-action="record-payment" data-id="${i.id}">Record</button>` : ""}${admin && i.status === "Overdue" && Number(i.late_fee) === 0 ? `<button class="link-action" data-action="assess-fee" data-id="${i.id}">Late charge</button>` : ""}</div></td></tr>`).join("");
}
function paymentRows(items, admin) {
  if (!items.length) return '<tr><td colspan="7"><div class="empty-state">No payments recorded yet.</div></td></tr>';
  return items.map((p) => `<tr><td><b>WL-R${String(p.id).padStart(6,"0")}</b></td><td>${customerCell(p.full_name,p.customer_code)}</td><td>${esc(p.loan_code)} · ${paymentWeekLabel(p.covered_weeks,p.installment_number)}</td><td>${dateLabel(p.payment_date)}</td><td><b>${money(p.amount)}</b></td><td>${esc(p.transaction_reference || "—")}</td><td>${admin ? `<button class="link-action" data-action="correct-payment" data-id="${p.id}">Correct</button>` : `<button class="link-action" data-action="receipt" data-id="${p.id}">Receipt</button>`}</td></tr>`).join("");
}

async function renderReports() {
  const report = await API.reports();
  const collected = report.monthly.reduce((sum, item) => sum + Number(item.collected), 0);
  root.innerHTML = `${pageHeader("Reports", "Portfolio performance and collection activity for operational review.", `<div class="page-actions"><button class="button" data-action="download-report">Export report ↓</button></div>`)}
    <section class="report-grid">
      <article class="metric-card report-card"><div class="metric-title">COLLECTED IN TRACKED MONTHS</div><div class="metric-value">${money(collected)}</div><div class="metric-caption">Based on recorded payment dates</div></article>
      <article class="metric-card report-card"><div class="metric-title">OVERDUE INSTALLMENTS</div><div class="metric-value">${report.overdue.installments}</div><div class="metric-caption">${money(report.overdue.amount)} balance past due</div></article>
      <article class="metric-card report-card"><div class="metric-title">REPORTING PERIOD</div><div class="metric-value">${report.monthly.length || 0} months</div><div class="metric-caption">Months containing payment records</div></article>
    </section>
    <section class="bottom-grid">
      <article class="table-card"><div class="table-header"><div><div class="table-title">Monthly collection report</div><div class="table-caption">Grouped by payment date</div></div></div><div class="table-scroll"><table><thead><tr><th>Month</th><th>Payments</th><th>Total collected</th></tr></thead><tbody>${report.monthly.length ? report.monthly.map((r) => `<tr><td>${esc(new Date(r.period+"-01T00:00:00").toLocaleDateString("en",{month:"long",year:"numeric"}))}</td><td>${r.payment_count}</td><td><b>${money(r.collected)}</b></td></tr>`).join("") : '<tr><td colspan="3"><div class="empty-state">No collection data available.</div></td></tr>'}</tbody></table></div></article>
      <article class="table-card"><div class="table-header"><div><div class="table-title">Customer collection summary</div><div class="table-caption">Top customers by recorded amount</div></div></div><div class="table-scroll"><table><thead><tr><th>Customer</th><th>Loans</th><th>Collected</th></tr></thead><tbody>${report.customers.map((c) => `<tr><td>${customerCell(c.full_name,c.customer_code)}</td><td>${c.loans}</td><td><b>${money(c.collected)}</b></td></tr>`).join("") || '<tr><td colspan="3"><div class="empty-state">No customer records.</div></td></tr>'}</tbody></table></div></article>
    </section>`;
}

async function openCustomerForm(customer) {
  const admin = (Session.get() || {}).role === "admin";
  const data = customer || { full_name: "", mobile: "", address: "", email: "", registration_date: localDateISO(new Date()), status: "Active" };
  const staff = admin ? await API.staff() : [];
  modal(`<div class="modal-heading"><div><h2 id="modalTitle">${customer ? "Edit customer" : "Add a customer"}</h2><p>Customer information is stored in this demo database.</p></div><button class="modal-close" data-action="close-modal">×</button></div>
    <form id="customerForm"><div class="form-grid">
      <div class="form-group full"><label class="form-label">Full name *</label><input class="form-input" name="full_name" maxlength="120" required value="${esc(data.full_name)}"></div>
      <div class="form-group"><label class="form-label">Mobile number *</label><input class="form-input" name="mobile" inputmode="tel" required value="${esc(data.mobile)}"></div>
      <div class="form-group"><label class="form-label">Email (optional)</label><input class="form-input" name="email" type="email" value="${esc(data.email || "")}"></div>
      <div class="form-group full"><label class="form-label">Address *</label><textarea class="form-textarea" name="address" maxlength="500" required>${esc(data.address)}</textarea></div>
      <div class="form-group"><label class="form-label">Registration date</label><input class="form-input" name="registration_date" type="date" required value="${esc(data.registration_date)}" ${customer ? "readonly" : ""}></div>
      <div class="form-group"><label class="form-label">Customer status</label><select class="form-select" name="status"><option ${data.status==="Active"?"selected":""}>Active</option><option ${data.status==="Inactive"?"selected":""}>Inactive</option></select></div>
      <div class="form-group full"><label class="form-label">Assigned staff</label><select class="form-select" name="assigned_staff_id"><option value="">Unassigned</option>${staff.map((member) => `<option value="${member.id}" ${String(data.assigned_staff_id || "")===String(member.id)?"selected":""}>${esc(member.full_name)}</option>`).join("")}</select></div>
    </div><div class="modal-footer"><button type="button" class="button" data-action="close-modal">Cancel</button><button class="button button-primary" type="submit">${customer ? "Save changes" : "Create customer"}</button></div></form>`);
  $("customerForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = Object.fromEntries(new FormData(event.currentTarget).entries());
    form.assigned_staff_id = form.assigned_staff_id || null;
    try {
      const saved = await API.saveCustomer(form, customer && customer.id);
      closeModal(); toast(customer ? "Customer updated." : `Customer created · ${saved.customer_code}`);
      if (currentPage === "customers") await renderCustomers($("customerSearch") ? $("customerSearch").value : "");
      else if (currentPage === "overview") await renderOverview();
    } catch (error) { toast(error.message, true); }
  });
}

async function openCustomerProfile(id) {
  const result = await API.customer(id);
  const c = result.customer;
  modal(`<div class="modal-heading"><div><h2>${esc(c.full_name)}</h2><p>${esc(c.customer_code)} · Customer profile</p></div><button class="modal-close" data-action="close-modal">×</button></div>
    <div class="form-grid"><div class="form-group"><span class="form-label">Mobile</span><b>${esc(c.mobile)}</b></div><div class="form-group"><span class="form-label">Email</span><b>${esc(c.email || "Not provided")}</b></div><div class="form-group full"><span class="form-label">Address</span><b>${esc(c.address)}</b></div><div class="form-group"><span class="form-label">Registered</span><b>${dateLabel(c.registration_date)}</b></div><div class="form-group"><span class="form-label">Status</span><b>${esc(c.status)}</b></div></div>
    <h3 class="subsection-title">Loan history</h3>${result.loans.length ? `<div class="installment-list">${result.loans.map((l) => `<div class="installment-item"><div><b>${esc(l.loan_code)}</b><small>${money(l.principal)} principal · ${l.weeks} weeks</small></div><span class="status-pill ${statusClass(l.status)}">${esc(l.status)}</span></div>`).join("")}</div>` : '<div class="empty-state">This customer does not have any loans yet.</div>'}<div class="modal-footer"><button class="button" data-action="close-modal">Close</button></div>`);
}

async function openLoanForm(existing) {
  const customers = await API.customers();
  const active = customers.filter((c) => c.status === "Active");
  if (!active.length) { toast("Create an active customer before creating a loan.", true); return; }
  const existingLoan = existing ? (await API.loan(existing.id)).loan : null;
  modal(`<div class="modal-heading"><div><h2>${existingLoan ? "Edit loan terms" : "Create a loan"}</h2><p>Repayment schedule is calculated in equal weekly installments.</p></div><button class="modal-close" data-action="close-modal">×</button></div>
    <form id="loanForm"><div class="form-grid">
      <div class="form-group full"><label class="form-label">Customer *</label><select class="form-select" name="customer_id" required>${active.map((c) => `<option value="${c.id}" ${existingLoan && Number(existingLoan.customer_id)===Number(c.id)?"selected":""}>${esc(c.customer_code)} · ${esc(c.full_name)}</option>`).join("")}</select></div>
      <div class="form-group"><label class="form-label">Principal amount (₹) *</label><input class="form-input" type="number" min="1" step="0.01" name="principal" id="loanPrincipal" value="${existingLoan ? existingLoan.principal : ""}" required></div>
      <div class="form-group"><label class="form-label">Interest / disclosed charges (₹)</label><input class="form-input" type="number" min="0" step="0.01" name="interest_amount" id="loanInterest" value="${existingLoan ? existingLoan.interest_amount : 0}" required></div>
      <div class="form-group"><label class="form-label">Repayment term</label><input class="form-input" type="number" min="10" max="10" name="weeks" id="loanWeeks" value="10" readonly required><span class="input-hint">Fixed term · 10 weekly installments</span></div>
      <div class="form-group"><label class="form-label">Start date *</label><input class="form-input" type="date" name="start_date" id="loanStart" value="${existingLoan ? existingLoan.start_date : localDateISO(new Date())}" required></div>
      <div class="form-group"><label class="form-label">Example late charge per missed installment (₹)</label><input class="form-input" type="number" min="0" step="0.01" name="late_fee_amount" id="lateFeeAmount" value="${existingLoan ? existingLoan.late_fee_amount : 0}"><span class="input-hint">Only applicable when disclosed and approved; never auto-assessed.</span></div>
      <div class="form-group"><label class="form-label">Disclosure confirmation</label><label class="input-hint"><input type="checkbox" name="late_fee_disclosed" id="lateFeeDisclosure" ${existingLoan && existingLoan.late_fee_disclosed ? "checked" : ""}> Charge is disclosed in the agreement</label></div>
    </div><div class="calculation-box"><div><small>Total repayment</small><b id="totalRepayment">₹0</b></div><div><small>Weekly installment</small><b id="weeklyInstallment">₹0</b></div><div><small>Estimated end date</small><b id="loanEnd">—</b></div><div><small>Schedule</small><b>Weekly · no compounding</b></div></div>
    <div class="modal-footer"><button type="button" class="button" data-action="close-modal">Cancel</button><button class="button button-primary" type="submit">Create schedule</button></div></form>`);
  const updateCalc = () => {
    const principal = Number($("loanPrincipal").value || 0), interest = Number($("loanInterest").value || 0);
    const weeks = Math.max(1, Number($("loanWeeks").value || 1));
    const start = parseDateOnly($("loanStart").value);
    $("totalRepayment").textContent = money(principal + interest);
    $("weeklyInstallment").textContent = money((principal + interest) / weeks);
    if (start) start.setDate(start.getDate() + 7 * weeks);
    $("loanEnd").textContent = start ? start.toLocaleDateString("en-IN",{day:"numeric",month:"short",year:"numeric"}) : "—";
  };
  ["loanPrincipal","loanInterest","loanStart"].forEach((id) => $(id).addEventListener("input", updateCalc));
  updateCalc();
  $("loanForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const payload = {
      customer_id: form.get("customer_id"), principal: form.get("principal"),
      interest_amount: form.get("interest_amount"), weeks: form.get("weeks"),
      start_date: form.get("start_date"), late_fee_amount: form.get("late_fee_amount") || 0,
      late_fee_disclosed: $("lateFeeDisclosure").checked,
    };
    try {
      const saved = existingLoan ? await API.saveLoan(existingLoan.id, payload) : await API.createLoan(payload);
      closeModal(); toast(`${existingLoan ? "Loan updated" : "Loan created"} · weekly installment ${money(saved.weekly_installment)}`);
      await navigate(currentPage === "overview" ? "overview" : "loans");
    } catch (error) { toast(error.message, true); }
  });
}

async function openLoanDetails(id) {
  const data = await API.loan(id);
  const loan = data.loan;
  const admin = (Session.get() || {}).role === "admin";
  const missed = data.schedule.filter((item) => item.status === "Overdue").length;
  modal(`<div class="modal-heading"><div><h2>${esc(loan.loan_code)}</h2><p>${esc(loan.full_name)} · ${esc(loan.customer_code)}</p></div><button class="modal-close" data-action="close-modal">×</button></div>
    <div class="calculation-box"><div><small>Original principal</small><b>${money(loan.principal)}</b></div><div><small>Amount paid</small><b>${money(data.amount_paid)}</b></div><div><small>Remaining principal</small><b>${money(data.remaining_principal)}</b></div><div><small>Interest / disclosed</small><b>${money(loan.interest_amount)}</b></div><div><small>Loan start date</small><b>${dateLabel(loan.start_date)}</b></div><div><small>Loan end date</small><b>${dateLabel(loan.end_date)}</b></div><div><small>Next installment</small><b>${dateLabel(data.next_due)}</b></div><div><small>Missed installments</small><b>${missed}</b></div></div>
    <h3 class="subsection-title">Weekly repayment schedule</h3><div class="installment-list">${data.schedule.map((item) => {
      const accruedOutstanding = Math.max(0, item.accrued_interest_due - item.accrued_interest_paid - item.accrued_interest_waived);
      return `<div class="installment-item"><div class="installment-meta"><span class="installment-number">${item.installment_number}</span><div><b>Week ${item.installment_number} · ${dateLabel(item.due_date)}</b><small>Principal ${money(item.principal_due)} · Scheduled interest ${money(item.interest_due)} · Accrued interest ${money(accruedOutstanding)} · Late charge ${money(item.late_fee)}</small>${admin && accruedOutstanding > 0 && !item.interest_accrual_cancelled_at ? `<button class="link-action" data-action="cancel-accrued-interest" data-id="${item.id}" data-loan-id="${loan.id}">Cancel accrued interest</button>` : ""}</div></div><div class="installment-amount"><b>${money(item.balance)}</b><small><span class="status-pill ${statusClass(item.status)}">${esc(item.status)}</span></small></div></div>`;
    }).join("")}</div>
    <h3 class="subsection-title" style="margin-top:16px">Payment history</h3>${data.payments.length ? `<div class="installment-list">${data.payments.map((p) => `<div class="installment-item"><div><b>${paymentWeekLabel(p.covered_weeks,p.installment_number)} · ${dateLabel(p.payment_date)}</b><small>${esc(p.transaction_reference || "No transaction reference")}</small></div><b>${money(p.amount)}</b></div>`).join("")}</div>` : '<div class="empty-state">No payment history yet.</div>'}<div class="modal-footer"><button class="button" data-action="close-modal">Close</button></div>`);
}

async function openPaymentForm(id) {
  const item = installmentCache.find((x) => Number(x.id) === Number(id)) || (await API.installments()).find((x) => Number(x.id) === Number(id));
  if (!item) { toast("Installment not found.", true); return; }
  const loan = await API.loan(item.loan_id);
  const billRows = loan.schedule.filter((row) => row.installment_number <= item.installment_number);
  const principalDue = billRows.reduce((total, row) => total + Math.max(0, row.principal_due - row.principal_paid), 0);
  const interestDue = billRows.reduce((total, row) => total + Math.max(0, row.interest_due - row.interest_paid), 0);
  const accruedInterestDue = billRows.reduce((total, row) => total + Math.max(0, row.accrued_interest_due - row.accrued_interest_paid - row.accrued_interest_waived), 0);
  const lateFeeDue = billRows.reduce((total, row) => total + Math.max(0, row.late_fee - row.late_fee_paid), 0);
  const roundMoney = (value) => Math.round((value + Number.EPSILON) * 100) / 100;
  const bill = {
    principal: roundMoney(principalDue),
    interest: roundMoney(interestDue),
    accrued_interest: roundMoney(accruedInterestDue),
    late_fee: roundMoney(lateFeeDue),
  };
  const billTotal = roundMoney(bill.principal + bill.interest + bill.accrued_interest + bill.late_fee);
  const includedWeeks = billRows
    .filter((row) => row.principal_due + row.interest_due + row.accrued_interest_due - row.accrued_interest_waived + row.late_fee > row.amount_paid)
    .map((row) => row.installment_number);
  if (billTotal <= 0) { toast("There are no unpaid installments through this week.", true); return; }
  modal(`<div class="modal-heading"><div><h2>Record consolidated payment</h2><p>${esc(item.full_name)} · ${esc(item.loan_code)} · Through Week ${item.installment_number}</p></div><button class="modal-close" data-action="close-modal">×</button></div>
    <div class="calculation-box"><div><small>Principal outstanding</small><b>${money(bill.principal)}</b></div><div><small>Scheduled interest outstanding</small><b>${money(bill.interest)}</b></div><div><small>Accrued interest outstanding</small><b>${money(bill.accrued_interest)}</b></div><div><small>Late charges outstanding</small><b>${money(bill.late_fee)}</b></div><div><small>Consolidated total due</small><b>${money(billTotal)}</b></div><div><small>Unpaid weeks included</small><b>${paymentWeekLabel(includedWeeks)}</b></div></div>
    <form id="paymentForm"><input type="hidden" name="installment_id" value="${item.id}"><div class="form-grid">
      <div class="form-group"><label class="form-label">Payment amount (₹) *</label><input class="form-input" name="amount" type="number" min="0.01" max="${billTotal}" step="0.01" value="${billTotal.toFixed(2)}" required></div>
      <div class="form-group"><label class="form-label">Payment date *</label><input class="form-input" name="payment_date" type="date" value="${localDateISO(new Date())}" max="${localDateISO(new Date())}" required></div>
      <div class="form-group full"><label class="form-label">Transaction reference (optional)</label><input class="form-input" name="transaction_reference" maxlength="100" placeholder="Manual receipt / reference only"></div>
    </div><p class="input-hint">Recording only. This prototype does not process a transfer or verify funds.</p>
    <div class="modal-footer"><button type="button" class="button" data-action="close-modal">Cancel</button><button class="button button-primary" type="submit">Save payment</button></div></form>`);
  $("paymentForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const payload = Object.fromEntries(new FormData(event.currentTarget).entries());
    payload.amount = Number(payload.amount);
    try {
      const receipt = await API.recordPayment(payload);
      closeModal();
      toast("Payment recorded successfully.");
      await renderCollections($("statusFilter") ? $("statusFilter").value : "");
      showReceipt(receipt.id, item, { ...payload, ...receipt });
    } catch (error) { toast(error.message, true); }
  });
}

function showReceipt(id, item, payment) {
  const applied = payment.applied || {
    principal: payment.applied_principal || 0,
    interest: payment.applied_interest || 0,
    accrued_interest: payment.applied_accrued_interest || 0,
    late_fee: payment.applied_late_fee || 0,
  };
  modal(`<div class="modal-heading"><div><h2>Payment receipt</h2><p>Demo receipt · ${esc("WL-R" + String(id).padStart(6,"0"))}</p></div><button class="modal-close" data-action="close-modal">×</button></div>
    <div class="auth-demo" style="margin:0 0 15px"><span class="demo-dot"></span><span>Management record only. Not proof of a bank transfer or cleared funds.</span></div>
    <div class="form-grid"><div class="form-group"><span class="form-label">Customer</span><b>${esc(item.full_name)}</b></div><div class="form-group"><span class="form-label">Loan / weeks covered</span><b>${esc(item.loan_code)} · ${paymentWeekLabel(payment.covered_weeks,item.installment_number)}</b></div><div class="form-group"><span class="form-label">Amount recorded</span><b>${money(payment.amount)}</b></div><div class="form-group"><span class="form-label">Principal applied</span><b>${money(applied.principal)}</b></div><div class="form-group"><span class="form-label">Scheduled interest applied</span><b>${money(applied.interest)}</b></div><div class="form-group"><span class="form-label">Accrued interest applied</span><b>${money(applied.accrued_interest)}</b></div><div class="form-group"><span class="form-label">Late charges applied</span><b>${money(applied.late_fee)}</b></div><div class="form-group"><span class="form-label">Date recorded</span><b>${dateLabel(payment.payment_date)}</b></div><div class="form-group full"><span class="form-label">Transaction reference</span><b>${esc(payment.transaction_reference || "—")}</b></div></div><div class="modal-footer"><button class="button" data-action="close-modal">Close</button><button class="button button-primary" data-action="print-receipt">Print receipt</button></div>`);
}

async function openPaymentCorrection(id) {
  const payment = paymentCache.find((item) => Number(item.id) === Number(id));
  if (!payment) { toast("Payment record was not found.", true); return; }
  modal(`<div class="modal-heading"><div><h2>Correct payment record</h2><p>Changes are recorded in the audit log. This does not reverse a real transfer.</p></div><button class="modal-close" data-action="close-modal">×</button></div>
    <form id="correctionForm"><div class="form-grid"><div class="form-group"><label class="form-label">Amount (₹)</label><input class="form-input" name="amount" type="number" min="0.01" step="0.01" value="${payment.amount}" required></div><div class="form-group"><label class="form-label">Payment date</label><input class="form-input" name="payment_date" type="date" value="${payment.payment_date}" max="${localDateISO(new Date())}" required></div><div class="form-group full"><label class="form-label">Transaction reference</label><input class="form-input" name="transaction_reference" maxlength="100" value="${esc(payment.transaction_reference || "")}"></div></div>
    <div class="modal-footer"><button type="button" class="button" data-action="close-modal">Cancel</button><button class="button button-primary" type="submit">Save correction</button></div></form>`);
  $("correctionForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const payload = Object.fromEntries(new FormData(event.currentTarget).entries());
    try {
      await API.correctPayment(id, payload);
      closeModal(); toast("Payment corrected. Audit trail updated.");
      await renderCollections();
    } catch (error) { toast(error.message, true); }
  });
}

function exportCsv(filename, rows) {
  const quote = (value) => '"' + String(value == null ? "" : value).replace(/"/g, '""') + '"';
  const csv = rows.map((row) => row.map(quote).join(",")).join("\r\n");
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  link.download = filename;
  link.click();
  URL.revokeObjectURL(link.href);
}

document.addEventListener("click", async (event) => {
  const pageControl = event.target.closest("[data-page-key]");
  if (pageControl && !pageControl.disabled) {
    pageState[pageControl.dataset.pageKey] = Number(pageControl.dataset.page);
    if (pageControl.dataset.pageKey === "customers") await renderCustomers($("customerSearch") ? $("customerSearch").value : "");
    if (pageControl.dataset.pageKey === "loans") await renderLoans($("loanSearch") ? $("loanSearch").value : "");
    if (pageControl.dataset.pageKey === "installments" || pageControl.dataset.pageKey === "payments") {
      await renderCollections($("statusFilter") ? $("statusFilter").value : "");
    }
    return;
  }
  const button = event.target.closest("[data-action]");
  if (!button) return;
  const action = button.dataset.action;
  const id = button.dataset.id;
  try {
    if (action === "close-modal") closeModal();
    if (action === "go-collections") navigate("collections");
    if (action === "go-loans") navigate("loans");
    if (action === "add-customer") await openCustomerForm();
    if (action === "new-loan") await openLoanForm();
    if (action === "edit-loan") await openLoanForm({ id });
    if (action === "view-customer") await openCustomerProfile(id);
    if (action === "edit-customer") {
      const customer = customerCache.find((item) => Number(item.id) === Number(id));
      if (customer) await openCustomerForm(customer);
    }
    if (action === "delete-customer" && confirm("Delete this customer? Customers with loan history cannot be deleted.")) {
      await API.deleteCustomer(id); toast("Customer deleted."); await renderCustomers($("customerSearch") ? $("customerSearch").value : "");
    }
    if (action === "view-loan") await openLoanDetails(id);
    if (action === "delete-loan" && confirm("Delete this loan and its schedule? Loans with recorded payments cannot be deleted.")) {
      await API.deleteLoan(id); toast("Loan deleted."); await renderLoans();
    }
    if (action === "record-payment") await openPaymentForm(id);
    if (action === "assess-fee" && confirm("Assess the disclosed late charge for this missed installment? This can only be done once.")) {
      const result = await API.assessLateCharge(id); toast(`Disclosed late charge of ${money(result.amount)} assessed.`); await renderCollections("Overdue");
    }
    if (action === "cancel-accrued-interest" && confirm("Cancel the remaining accrued interest for this installment? This waives the outstanding amount and stops future accrual.")) {
      const result = await API.cancelAccruedInterest(id);
      toast(`Accrued interest of ${money(result.waived_amount)} cancelled.`);
      await openLoanDetails(button.dataset.loanId);
    }
    if (action === "correct-payment") await openPaymentCorrection(id);
    if (action === "receipt") {
      const payment = paymentCache.find((item) => Number(item.id) === Number(id));
      if (payment) showReceipt(payment.id, payment, payment);
    }
    if (action === "print-receipt") window.print();
    if (action === "download-payments") {
      exportCsv("weeklyloan-payments.csv", [["Receipt","Customer","Loan","Installment","Payment date","Amount","Reference"],
        ...paymentCache.map((p) => ["WL-R"+String(p.id).padStart(6,"0"),p.full_name,p.loan_code,p.installment_number,p.payment_date,p.amount,p.transaction_reference])]);
    }
    if (action === "download-report") {
      const report = await API.reports();
      exportCsv("weeklyloan-monthly-report.csv", [["Month","Payment count","Collected"], ...report.monthly.map((r) => [r.period,r.payment_count,r.collected])]);
    }
  } catch (error) { toast(error.message, true); }
});

$("modalBackdrop").addEventListener("click", (event) => {
  if (event.target === $("modalBackdrop")) closeModal();
});
document.addEventListener("keydown", (event) => { if (event.key === "Escape") closeModal(); });
initialize();
