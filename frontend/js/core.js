// Outils communs. Les données sont toujours insérées comme texte (jamais via innerHTML).
export function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "class") el.className = value;
    else if (key in el) el[key] = value;
    else el.setAttribute(key, value);
  }
  el.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return el;
}

export const session = {
  get token() { return sessionStorage.getItem("ana_token"); },
  set token(value) { value ? sessionStorage.setItem("ana_token", value) : sessionStorage.removeItem("ana_token"); },
};

export function logout() {
  session.token = null;
  location.href = "/";
}

// Indicateur de chargement : bloque les doubles clics et s'affiche si l'attente dure.
const loader = h("div", { class: "loader", role: "status", "aria-label": "Chargement" });
let waiting = 0;

export async function api(path, options = {}) {
  if (options.method === "PUT") return request(path, options); // sauvegarde automatique : discrète
  waiting++;
  (document.querySelector("dialog[open]") || document.body).append(loader);
  try {
    return await request(path, options);
  } finally {
    if (--waiting === 0) loader.remove();
  }
}

async function request(path, { method = "GET", body, raw = false } = {}) {
  const headers = {};
  if (session.token) headers.Authorization = `Bearer ${session.token}`;
  if (body && !(body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(`/api/v1${path}`, { method, headers, body });
  } catch {
    throw new Error("Serveur injoignable. Vérifiez votre connexion.");
  }
  if (response.status === 401 && !path.startsWith("/auth/login")) logout();
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    const detail = Array.isArray(data.detail)
      ? data.detail.map((d) => `${d.loc.at(-1)} : ${d.msg}`).join("\n")
      : data.detail;
    throw new Error(detail || `Erreur ${response.status}`);
  }
  if (raw) return response;
  return response.status === 204 ? null : response.json();
}

export const date = (value) => (value ? new Date(value).toLocaleString("fr-FR") : "—");

// Date du serveur → valeur d'un champ datetime-local (heure de l'appareil).
const localInput = (value) => {
  if (!value) return "";
  const d = new Date(value);
  return new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
};

export const period = (x) => [x.opens_at && `Ouvre le ${date(x.opens_at)}`, x.closes_at && `Ferme le ${date(x.closes_at)}`]
  .filter(Boolean).join(" · ");

export function table(headers, rows) {
  if (!rows.length) return h("p", { class: "card muted" }, "Aucun élément pour le moment.");
  return h("div", { class: "table-wrap" }, h("table", {},
    h("thead", {}, h("tr", {}, headers.map((t) => h("th", {}, t)))),
    h("tbody", {}, rows.map((cells) => h("tr", {}, cells.map((c) => h("td", {}, c)))))));
}

export function download(blob, name) {
  const url = URL.createObjectURL(blob);
  h("a", { href: url, download: name }).click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function showError(container, error) {
  container.querySelector(":scope > .error")?.remove();
  container.prepend(h("p", { class: "error", role: "alert" }, error.message));
}

// Fenêtre de formulaire. fields : {name, label, type, value, options, required}
export function formDialog(title, fields, onSubmit, submitLabel = "Enregistrer") {
  const inputs = {};
  const rows = fields.map((f) => {
    let input;
    if (f.type === "select") {
      input = h("select", {}, f.options.map(([v, t]) => h("option", { value: v }, t)));
      if (f.value !== undefined) input.value = f.value;
    } else if (f.type === "textarea") {
      input = h("textarea", { value: f.value ?? "" });
    } else if (f.type === "checkbox") {
      input = h("input", { type: "checkbox", checked: f.value ?? false });
    } else if (f.type === "datetime-local") {
      input = h("input", { type: f.type, value: localInput(f.value) });
    } else {
      input = h("input", { type: f.type || "text", value: f.value ?? "", step: f.step, min: f.min, max: f.max });
    }
    if (f.required) input.required = true;
    if (f.disabled) input.disabled = true;
    inputs[f.name] = input;
    return f.type === "checkbox"
      ? h("label", { class: "check" }, input, f.label)
      : h("label", {}, f.label, input);
  });
  const form = h("form", {},
    h("h2", {}, title), rows,
    h("div", { class: "actions", style: null },
      h("button", { type: "submit" }, submitLabel),
      h("button", { type: "button", class: "secondary", onclick: () => dialog.close() }, "Annuler")));
  const dialog = h("dialog", { onclose: () => dialog.remove() }, form);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const values = {};
    for (const f of fields) {
      const input = inputs[f.name];
      if (f.type === "checkbox") values[f.name] = input.checked;
      else if (f.type === "number") values[f.name] = input.value === "" ? null : Number(input.value);
      else if (f.type === "datetime-local") values[f.name] = input.value ? new Date(input.value).toISOString() : null;
      else values[f.name] = input.value;
    }
    try {
      await onSubmit(values);
      dialog.close();
    } catch (error) {
      showError(form, error);
    }
  });
  document.body.append(dialog);
  dialog.showModal();
  return { inputs, form };
}

export function passwordDialog() {
  formDialog("Changer mon mot de passe", [
    { name: "current_password", label: "Mot de passe actuel", type: "password", required: true },
    { name: "new_password", label: "Nouveau mot de passe (8 caractères min.)", type: "password", required: true },
  ], async (values) => {
    const result = await api("/auth/password", { method: "POST", body: values });
    session.token = result.access_token;
  });
}

// Coquille commune : barre latérale + routage par #/...
export async function startApp(role, links, render) {
  if (!session.token) return logout();
  const user = await api("/auth/me");
  const isStudent = user.role === "student";
  if (isStudent !== (role === "student")) return void (location.href = isStudent ? "/student/" : "/admin/");
  if (typeof links === "function") links = links(user);
  const main = h("main");
  const nav = links.map(([hash, label]) => h("a", { href: hash }, label));
  document.getElementById("app").replaceChildren(h("div", { class: "layout" },
    h("nav", { class: "sidebar" },
      h("p", { class: "brand" }, h("img", { src: "/img/logo-icon.png", alt: "" }), "ANA ", h("span", {}, "Learning")), nav,
      h("div", { class: "spacer" }),
      h("p", { class: "who" }, user.full_name, h("br"), user.establishment || [{ super_admin: "Administrateur principal", school_admin: "Super admin", admin: "Administrateur" }[user.role],
        user.managed.length ? ` · ${user.managed.join(", ")}` : ""]),
      h("button", { onclick: passwordDialog }, "Mot de passe"),
      h("button", { onclick: logout }, "Déconnexion")),
    main));
  let sequence = 0;
  const route = async () => {
    const current = ++sequence;
    const parts = location.hash.slice(2).split("/");
    nav.forEach((a) => a.classList.toggle("active", a.hash === `#/${parts[0] || "accueil"}`));
    const view = h("div");
    try {
      await render(parts, view, route);
    } catch (error) {
      showError(view, error);
    }
    if (current === sequence) main.replaceChildren(view);
  };
  window.addEventListener("hashchange", route);
  await route();
}