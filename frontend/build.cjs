// Compile the copied nanobot components into the two offline assets served by Personalbot.
const fs = require("node:fs");
const path = require("node:path");
const esbuild = require("esbuild");
const postcss = require("postcss");
const tailwind = require("tailwindcss");
const selectorParser = require("postcss-selector-parser");

process.chdir(__dirname);
const out = path.resolve("../app/web");

async function build() {
  const result = await esbuild.build({
    absWorkingDir:__dirname, entryPoints: ["entry.tsx"], outfile: path.join(out, "apps.js"),
    nodePaths: require.resolve.paths("react"),
    alias: { "@": path.resolve("src") },
    plugins: [{name:"static-scroll-lock",setup(build) {
      build.onResolve({filter:/^react-remove-scroll-bar$/}, () => ({path:path.resolve("src/scroll-lock.tsx")}));
    }}],
    bundle: true, write: false, minify: true, metafile: true, jsx: "automatic",
    target: "es2020", loader: { ".svg": "dataurl" },
    define: { "process.env.NODE_ENV": '"production"' },
    legalComments: "inline",
  });
  const styles = ["styles/tokens.css", "components/settings/shared/settings-layout.css",
    "components/settings/shared/catalog-layout.css", "components/ui/control-treatments.css",
    "components/ui/segmented-control.css"].map(name => fs.readFileSync("src/" + name, "utf8"));
  const bundledCss = result.outputFiles.find(file => file.path.endsWith(".css"));
  const css = ["@tailwind base; @tailwind components; @tailwind utilities;",
    ...styles, bundledCss?.text ?? ""].join("\n");
  const sheet = await postcss([tailwind("./tailwind.config.js")]).process(css, { from: undefined });
  // Radix menus and dialogs portal into document.body. Keep upstream's reset and
  // utilities scoped to the open Apps surface so they cannot restyle normal chat.
  sheet.root.walkRules(rule => {
    if (rule.parent.type === "atrule" && rule.parent.name.endsWith("keyframes")) return;
    rule.selector = selectorParser(selectors => {
      selectors.each(selector => {
        const first = selector.first;
        if ([":root", "html", "body"].includes(first?.value)) first.remove();
        else selector.prepend(selectorParser.combinator({ value: " " }));
        selector.prepend(selectorParser.className({ value: "pb-apps-open" }));
      });
    }).processSync(rule.selector);
  });
  const cssAsset = await esbuild.transform(sheet.root.toString(), { loader: "css", minify: true });
  fs.writeFileSync(path.join(out, "apps.css"), cssAsset.code);
  fs.writeFileSync(path.join(out, "apps.js"), result.outputFiles.find(file => file.path.endsWith(".js")).contents);

  const packages = new Set();
  for (const input of Object.keys(result.metafile.inputs)) {
    const match = input.replaceAll("\\", "/").match(/^((?:.*\/)?node_modules\/(?:@[^/]+\/)?[^/]+)\//);
    if (match) packages.add(path.resolve(match[1]));
  }
  const notices = [...packages].map(dir => {
    const manifest = JSON.parse(fs.readFileSync(path.join(dir, "package.json")));
    const license = fs.readdirSync(dir).find(name => /^licen[sc]e(?:[.-].*)?$/i.test(name));
    let terms;
    if (license) terms = fs.readFileSync(path.join(dir, license), "utf8");
    else if (manifest.license === "MIT") {
      const template = fs.readFileSync("../app/vendor/nanobot-LICENSE.txt", "utf8");
      terms = template.replace(/^Copyright.*$/m, "Author: " + (manifest.author?.name || manifest.author || manifest.name));
    } else throw new Error("Missing license for " + manifest.name);
    return manifest.name + " " + manifest.version + "\n" + terms;
  }).sort();
  fs.writeFileSync("../app/vendor/apps-third-party.txt", notices.join("\n\n"));
}
build().catch(error => { console.error(error); process.exitCode = 1; });
