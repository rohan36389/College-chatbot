// Chat button for any web page. Add one line before </body>:
//   <script src="http://YOUR-CHATBOT-ADDRESS/widget.js" defer></script>
(() => {
  if (window.__vjitChat) return;
  window.__vjitChat = true;
  const server = new URL(document.currentScript.src).origin;
  const host = document.createElement("div"), root = host.attachShadow({mode: "open"}); // keeps the website's styles out
  root.innerHTML = `<style>
    :host { all:initial; }
    button { position:fixed; right:20px; bottom:20px; z-index:2147483647; display:flex; align-items:center; gap:8px; height:52px; padding:0 20px; border:0; border-radius:26px;
      background:#12407a; color:#fff; font:600 16px system-ui,"Segoe UI",sans-serif; cursor:pointer; box-shadow:0 4px 14px rgba(0,0,0,.3); }
    button:hover { background:#0d3161; } button:focus-visible { outline:3px solid #fff; outline-offset:-6px; }
    svg { width:22px; height:22px; flex:none; }
    iframe { position:fixed; right:20px; bottom:84px; z-index:2147483647; width:400px; height:min(620px, calc(100dvh - 104px)); border:1px solid #c5ccd6; border-radius:14px;
      background:#fff; box-shadow:0 10px 36px rgba(0,0,0,.3); }
    [hidden] { display:none !important; }
    @media (max-width:500px) { iframe { inset:0 0 auto 0; width:100%; height:calc(100dvh - 76px); border:0; border-radius:0; } button { bottom:12px; right:12px; } }
  </style><iframe title="VJIT Assistant chat" hidden></iframe><button type="button" aria-expanded="false"></button>`;
  const frame = root.querySelector("iframe"), button = root.querySelector("button");
  const icon = d => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${d}"/></svg>`;
  const show = open => {
    if (open && !frame.src) frame.src = server + "/"; // loaded on first use, so the website stays fast
    frame.hidden = !open;
    button.setAttribute("aria-expanded", open);
    button.innerHTML = open ? icon("M6 6l12 12M18 6L6 18") + "Close" : icon("M21 12a8 8 0 0 1-8 8H4l2-3a8 8 0 1 1 15-5z") + "Ask VJIT";
  };
  button.onclick = () => show(frame.hidden);
  addEventListener("keydown", e => { if (e.key === "Escape" && !frame.hidden) { show(false); button.focus(); } });
  show(false);
  document.body.append(host);
})();
