import { $, json } from "../ui.js";

const names = { sqlite: "内置 SQLite", postgresql: "PostgreSQL", mysql: "MySQL" };

function message(text, failed = false) {
  const result = $("db-result");
  result.textContent = text;
  result.classList.toggle("failed", failed);
}

function connectionData(form) {
  const data = Object.fromEntries(new FormData(form));
  if (data.engine !== "sqlite") {
    data.tls = form.elements.tls.checked;
    data.host = data.host.trim();
  }
  return data;
}

function confirmSwitch(form, dialog) {
  if (!form.reportValidity()) return;
  const fields = form.elements;
  $("db-question").textContent = "迁移到 " + names[fields.engine.value] + "？";
  $("db-summary").textContent = fields.engine.value === "sqlite"
    ? "当前数据将替换本机旧数据库，文稿位置不变。"
    : `将当前记录迁移到 ${fields.host.value} / ${fields.database.value}，文稿位置不变。`;
  dialog.returnValue = "cancel";
  dialog.showModal();
}

export function databaseForm(ctx) {
  const form = $("db-form"), fields = form.elements;
  const dialog = $("db-confirm");
  let active;

  function changed() {
    const local = fields.engine.value === "sqlite";
    const editing = !local && $("db-change").hidden;
    $("db-connection").disabled = $("db-connection").hidden = !editing;
    $("db-test").hidden = !editing;
    $("db-apply").hidden = !editing && !(local && active.engine !== "sqlite");
    $("db-apply").disabled = !local;
    message("");
  }

  function load(config) {
    active = config;
    form.reset();
    fields.engine.value = config.engine;
    const address = config.engine === "sqlite" ? "" : ` · ${config.host}:${config.port} / ${config.database}`;
    $("db-current").textContent = "正在使用 " + names[config.engine] + address;
    choose();
  }

  function choose() {
    const engine = fields.engine.value;
    $("db-change").hidden = engine === "sqlite" || engine !== active.engine;
    fields.password.value = "";
    fields.database.value = "";
    fields.tls.checked = true;
    fields.port.value = engine === "mysql" ? 3306 : 5432;
    if (engine === active.engine && engine !== "sqlite") {
      for (const name of ["host", "port", "username"]) fields[name].value = active[name];
      fields.tls.checked = active.tls;
    }
    changed();
  }

  async function run(apply) {
    const data = connectionData(form);
    $("db-controls").disabled = true;
    message(apply ? "正在迁移…" : "正在连接…");
    try {
      await ctx.session.api("/admin/database/" + (apply ? "switch" : "test"), json(data));
      if (apply) {
        delete data.password;
        load(data);
        message("迁移完成");
      } else {
        $("db-apply").disabled = false;
        message("连接成功");
      }
    } catch (error) {
      $("db-apply").disabled = data.engine !== "sqlite";
      message(error.message, true);
    } finally {
      $("db-controls").disabled = false;
    }
  }

  form.oninput = event => event.target.name === "engine" ? choose() : changed();
  form.onsubmit = event => {
    event.preventDefault();
    if (fields.engine.value !== "sqlite") void run(false);
  };
  $("db-change").onclick = () => {
    $("db-change").hidden = true;
    changed();
    fields.host.focus();
  };
  $("db-apply").onclick = () => confirmSwitch(form, dialog);
  dialog.onclose = () => {
    if (dialog.returnValue === "apply") void run(true);
  };
  return { load };
}
