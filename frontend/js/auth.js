import { api, h, session, showError } from "./core.js";

const root = document.getElementById("app");
const go = (user) => { location.href = user.role === "student" ? "/student/" : "/admin/"; };

async function show(mode) {
  const register = mode === "register";
  const input = (label, props) => h("label", {}, label, h("input", { required: true, ...props }));
  let schools = [];
  if (register) schools = await api("/establishments");
  const form = h("form", { class: "card" },
    register && input("Nom complet", { name: "full_name", minLength: 2, autocomplete: "name" }),
    register && h("label", {}, "Établissement",
      h("select", { name: "establishment_id", required: true },
        h("option", { value: "" }, schools.length ? "Choisir…" : "Aucun établissement disponible"),
        schools.map((s) => h("option", { value: s.id }, s.name)))),
    input("Adresse e-mail", { name: "email", type: "email", autocomplete: "email" }),
    input("Mot de passe", {
      name: "password", type: "password", minLength: register ? 8 : 1,
      autocomplete: register ? "new-password" : "current-password",
    }),
    h("button", { type: "submit" }, register ? "Créer mon compte" : "Se connecter"),
    !register && h("p", { class: "muted" }, "Mot de passe oublié ? Demandez à l'administrateur de réinitialiser votre accès."));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const body = Object.fromEntries(new FormData(form));
    if (register) body.establishment_id = Number(body.establishment_id);
    try {
      const result = await api(register ? "/auth/register" : "/auth/login", { method: "POST", body });
      session.token = result.access_token;
      go(result.user);
    } catch (error) {
      showError(form, error);
    }
  });
  const tab = (name, label) => h("button", {
    type: "button", class: mode === name ? "" : "secondary", onclick: () => show(name),
  }, label);
  root.replaceChildren(h("div", { class: "auth" },
    h("h1", {}, h("img", { class: "logo", src: "/img/logo.png", alt: "ANA Mentorat Informatique" })),
    h("p", { class: "muted" }, "Apprendre par la pratique."),
    h("div", { class: "tabs" }, tab("login", "Connexion"), tab("register", "Inscription")),
    form));
}

if (session.token) api("/auth/me").then(go).catch(() => show("login"));
else show("login");
