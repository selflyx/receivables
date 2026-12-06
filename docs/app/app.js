// Runs the receivables package in the browser with Pyodide. Files stay in browser memory.
(function () {
  "use strict";

  var PYODIDE = "https://cdn.jsdelivr.net/pyodide/v0.27.2/full/";
  var $ = function (id) { return document.getElementById(id); };
  var py = null;
  var pages = {};       // report path -> HTML text
  var assets = {};      // report path -> Uint8Array (CSV, statements, drafts)
  var reportZip = null;
  var current = null;
  var history = [];

  function iso(d) {
    var pad = function (n) { return (n < 10 ? "0" : "") + n; };
    return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate());
  }
  var today = new Date();
  $("current-date").value = iso(today);
  $("previous-date").value = iso(new Date(today.getTime() - 7 * 864e5));

  function status(text, isError) {
    $("status").textContent = text || "";
    $("status").className = "status" + (isError ? " error" : "");
  }

  function busy(on) {
    $("run").disabled = on;
    $("sample").disabled = on;
  }

  function loadScript(src) {
    return new Promise(function (resolve, reject) {
      var s = document.createElement("script");
      s.src = src; s.onload = resolve;
      s.onerror = function () { reject(new Error("Could not load the engine. Check your connection and try again.")); };
      document.head.appendChild(s);
    });
  }

  async function engine() {
    if (py) return py;
    status("Loading the engine. First time only, about 10 MB…");
    await loadScript(PYODIDE + "pyodide.js");
    var p = await window.loadPyodide({ indexURL: PYODIDE });
    var bundle = await fetch("app/receivables.zip");
    if (!bundle.ok) throw new Error("Could not load the receivables bundle.");
    p.unpackArchive(await bundle.arrayBuffer(), "zip", { extractDir: "/app" });
    p.runPython("import sys; sys.path.insert(0, '/app')");
    py = p;
    return py;
  }

  async function put(p, file, path) {
    p.FS.writeFile(path, new Uint8Array(await file.arrayBuffer()));
  }

  function ext(file) {
    var m = /\.[^.]+$/.exec(file.name.toLowerCase());
    return m ? m[0] : ".csv";
  }

  var RUNNER = [
    "import io, json, os, shutil, contextlib, zipfile",
    "from receivables.cli import main",
    "def _call(argv):",
    "    out = io.StringIO()",
    "    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):",
    "        main(argv)",
    "    return json.loads(out.getvalue())",
    "def _collect(report):",
    "    base = os.path.dirname(report)",
    "    files = {}",
    "    buf = io.BytesIO()",
    "    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:",
    "        for folder, _, names in os.walk(base):",
    "            for name in names:",
    "                full = os.path.join(folder, name)",
    "                rel = os.path.relpath(full, base).replace(os.sep, '/')",
    "                with open(full, 'rb') as fh: data = fh.read()",
    "                files[rel] = data",
    "                z.writestr('receivables-report/' + rel, data)",
    "    return files, buf.getvalue()",
  ].join("\n");

  async function build(sample) {
    busy(true);
    status("");
    try {
      var form = {
        current: $("current").files[0], previous: $("previous").files[0],
        deposits: $("deposits").files[0], gl: $("gl").files[0],
      };
      if (!sample && !form.current) {
        status("Add this week's export first.", true);
        return;
      }
      var p = await engine();
      var xlsx = !sample && [form.current, form.previous, form.deposits, form.gl]
        .some(function (f) { return f && ext(f) === ".xlsx"; });
      if (xlsx) {
        status("Loading the workbook reader…");
        await p.loadPackage("openpyxl");
      }
      status("Building your report…");
      p.runPython("import shutil, os; shutil.rmtree('/work', ignore_errors=True); os.makedirs('/work/in')");
      p.runPython(RUNNER);
      var argv;
      if (sample) {
        p.runPython("shutil.copytree('/app/samples/clients', '/work/samples/clients')");
        p.globals.set("argv_first", p.toPy(["weekly", "--clients", "/work/samples/clients", "--out", "/work/out", "--as-of", "2026-11-24", "--json"]));
        p.runPython("_call(argv_first)");
        argv = ["weekly", "--clients", "/work/samples/clients", "--out", "/work/out", "--json"];
      } else {
        await put(p, form.current, "/work/in/current" + ext(form.current));
        argv = ["compare", "--current", "/work/in/current" + ext(form.current),
          "--current-date", $("current-date").value || iso(today),
          "--client", $("client").value.trim() || "My company", "--out", "/work/out", "--json"];
        if (form.previous) {
          await put(p, form.previous, "/work/in/previous" + ext(form.previous));
          argv.push("--previous", "/work/in/previous" + ext(form.previous), "--previous-date", $("previous-date").value);
        }
        if (form.deposits) { await put(p, form.deposits, "/work/in/deposits" + ext(form.deposits)); argv.push("--deposits", "/work/in/deposits" + ext(form.deposits)); }
        if (form.gl) { await put(p, form.gl, "/work/in/gl" + ext(form.gl)); argv.push("--gl", "/work/in/gl" + ext(form.gl)); }
        var cur = $("currency").value.trim();
        if (cur) argv.push("--currency", cur);
      }
      p.globals.set("argv_run", p.toPy(argv));
      var result = p.runPython("json.dumps(_call(argv_run))");
      result = JSON.parse(result);
      if (result.ok === false && result.error) {
        status(result.error, true);
        return;
      }
      p.globals.set("report_path", result.report);
      var packed = p.runPython("_collect(report_path)").toJs({ dict_converter: Object.fromEntries });
      pages = {}; assets = {};
      Object.keys(packed[0]).forEach(function (name) {
        var bytes = packed[0][name];
        if (/\.html$/.test(name)) pages[name] = new TextDecoder().decode(bytes);
        else assets[name] = bytes;
      });
      reportZip = packed[1];
      history = [];
      show("index.html");
      var failed = result.clients.reduce(function (n, c) {
        return n + c.checks.filter(function (k) { return !k.ok; }).length;
      }, 0);
      $("result-title").textContent = (sample ? "Sample data · " : "") + "Report as of " + result.as_of +
        (failed ? " · " + failed + " check" + (failed > 1 ? "s" : "") + " to review" : " · all checks passed");
      $("result").hidden = false;
      status("");
      $("result").scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (error) {
      status((error && error.message ? error.message.split("\n").filter(Boolean).pop() : String(error)), true);
    } finally {
      busy(false);
    }
  }

  function resolve(from, href) {
    var parts = from.split("/").slice(0, -1);
    href.split("/").forEach(function (piece) {
      if (piece === "..") parts.pop();
      else if (piece && piece !== ".") parts.push(piece);
    });
    return parts.join("/");
  }

  function download(name, bytes, type) {
    var url = URL.createObjectURL(new Blob([bytes], { type: type || "application/octet-stream" }));
    var a = document.createElement("a");
    a.href = url; a.download = name.split("/").pop();
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
  }

  function show(path, fromBack) {
    if (!pages[path]) return;
    if (current && !fromBack && current !== path) history.push(current);
    current = path;
    $("back").hidden = history.length === 0;
    var view = $("view");
    view.onload = function () {
      var doc = view.contentDocument;
      if (!doc) return;
      var fit = function () { view.style.height = Math.max(720, doc.documentElement.scrollHeight + 8) + "px"; };
      fit();
      if (window.ResizeObserver) new ResizeObserver(fit).observe(doc.body);
      doc.addEventListener("click", function (event) {
        var a = event.target.closest && event.target.closest("a[href]");
        if (!a) return;
        var href = a.getAttribute("href");
        if (!href || href.charAt(0) === "#") return;
        event.preventDefault();
        if (/^(https?:|mailto:)/i.test(href)) { window.open(href, "_blank", "noopener"); return; }
        var target = resolve(path, decodeURIComponent(href.split("#")[0]));
        if (pages[target]) show(target);
        else if (assets[target]) download(target, assets[target]);
      });
    };
    view.srcdoc = pages[path];
  }

  $("form").addEventListener("submit", function (e) { e.preventDefault(); build(false); });
  $("sample").addEventListener("click", function () { build(true); });
  $("back").addEventListener("click", function () { if (history.length) show(history.pop(), true); });
  $("download").addEventListener("click", function () {
    if (reportZip) download("receivables-report.zip", reportZip, "application/zip");
  });
  if (location.hash === "#sample") build(true);
})();
