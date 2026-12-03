"""The look of the page: one stylesheet, written into the page itself.

It follows the owner's chosen design: heavy uppercase headings, small
monospaced labels, one blue accent, white cards on a pale grey ground.

Every rule starts with #fareboard so the site's own theme cannot restyle the
page and the page cannot restyle the site. Nothing is loaded from another
address by this stylesheet: no font files, no images. It also holds no square
brackets, because WordPress reads square brackets in a page as commands. The
open-and-close arrow on each breakdown is the browser's own for that reason. The fonts named first
are used if the page has them (see FONTS_LINK); otherwise the next one in
each list is used.
"""

CSS = """
#fareboard{--ink:#2A2E33;--mid:#42464B;--soft:#6C7074;--blue:#2C7196;--deep:#1F5D7E;--rule:rgba(20,22,25,.15);
--card:#FFFFFF;--ground:#F7F8F9;--wash:#EEF1F3;
--sans:Archivo,"Helvetica Neue",Helvetica,Arial,sans-serif;
--mono:"JetBrains Mono",ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
box-sizing:border-box;max-width:720px;margin:0 auto;padding:0;background:var(--ground);color:var(--ink);
box-shadow:0 0 0 100vmax var(--ground);clip-path:inset(0 -100vmax);
font-family:var(--sans);font-size:16px;line-height:1.5;text-align:left;-webkit-text-size-adjust:100%}
#fareboard *,#fareboard *::before,#fareboard *::after{box-sizing:border-box}
#fareboard h1,#fareboard h2,#fareboard p,#fareboard ul,#fareboard ol,#fareboard li{margin:0;padding:0;
list-style:none;font-family:inherit;color:inherit;background:none;border:0}
#fareboard a{color:var(--deep);text-decoration:underline;text-underline-offset:2px}
#fareboard a:hover{color:var(--ink)}
#fareboard a:focus-visible,#fareboard summary:focus-visible{outline:2px solid var(--blue);outline-offset:2px}
#fareboard .fb-mono{font-family:var(--mono);font-size:11px;letter-spacing:.6px;text-transform:uppercase}
#fareboard .fb-bar{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px 16px;
padding:16px 20px;border-bottom:1px solid var(--rule)}
#fareboard .fb-bar a{color:var(--ink);text-decoration:none}
#fareboard .fb-bar a:hover{color:var(--blue)}
#fareboard .fb-site{font-weight:600;letter-spacing:.75px}
#fareboard .fb-nav{display:flex;flex-wrap:wrap;gap:6px 18px}
#fareboard .fb-brand{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;padding:22px 20px 0}
#fareboard .fb-brand-name{background:var(--blue);color:#FFFFFF;font-weight:900;font-size:15px;letter-spacing:1.5px;
text-transform:uppercase;padding:7px 10px 6px;line-height:1}
#fareboard .fb-brand-tag{color:var(--mid)}
#fareboard .fb-hero{padding:28px 20px 24px;display:flex;flex-direction:column;gap:14px}
#fareboard .fb-kicker{color:var(--deep)}
#fareboard .fb-headline{font-size:clamp(34px,10.5vw,54px);line-height:.95;font-weight:800;letter-spacing:-1.3px;
text-transform:uppercase;overflow-wrap:break-word}
#fareboard .fb-best-name{color:var(--blue)}
#fareboard .fb-best-total{font-size:clamp(48px,15vw,76px);font-weight:900;letter-spacing:-2px;line-height:1;
font-variant-numeric:tabular-nums}
#fareboard .fb-best-for{color:var(--mid)}
#fareboard .fb-changes{display:flex;flex-direction:column;gap:4px;color:var(--soft)}
#fareboard .fb-down{color:var(--deep);font-weight:600}
#fareboard .fb-up{color:var(--ink);font-weight:600}
#fareboard .fb-why{font-size:15px;line-height:1.5;color:var(--mid);max-width:60ch}
#fareboard .fb-why strong{color:var(--ink)}
#fareboard .fb-caveat{background:var(--card);border:1px solid var(--rule);padding:12px 14px;font-size:13.5px;
color:var(--mid)}
#fareboard .fb-caveat strong{color:var(--ink)}
#fareboard .fb-section{border-top:1px solid var(--rule);padding:22px 20px}
#fareboard .fb-head{display:flex;align-items:baseline;gap:10px;margin-bottom:14px}
#fareboard .fb-num{font-family:var(--mono);font-size:11px;color:var(--deep)}
#fareboard .fb-label{font-size:24px;line-height:1.1;font-weight:800;text-transform:uppercase;letter-spacing:-.3px}
#fareboard .fb-switch{position:absolute;width:1px;height:1px;margin:-1px;overflow:hidden;clip:rect(0 0 0 0);
white-space:nowrap;border:0}
#fb-friends:not(:checked)~.fb-view-friends{display:none}
#fb-friends:checked~.fb-view-family{display:none}
#fareboard .fb-toggle{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:14px;
cursor:pointer;font-size:13.5px;color:var(--mid);line-height:1.4}
#fareboard .fb-toggle-hint{display:block;font-size:10px;color:var(--soft)}
#fareboard .fb-track{flex-shrink:0;width:52px;height:30px;border-radius:15px;border:1px solid rgba(20,22,25,.3);
background:#DDE2E6;padding:3px;display:flex;justify-content:flex-start}
#fareboard .fb-view-friends .fb-track{background:var(--blue);border-color:var(--deep);justify-content:flex-end}
#fareboard .fb-knob{width:22px;height:22px;border-radius:11px;background:#FFFFFF;box-shadow:0 1px 2px rgba(0,0,0,.25)}
#fb-friends:focus-visible~.fb-view .fb-track{outline:2px solid var(--blue);outline-offset:2px}
#fareboard .fb-cards{display:flex;flex-direction:column;gap:8px}
#fareboard .fb-card{background:var(--card);border:1px solid var(--rule);padding:14px;display:flex;
justify-content:space-between;gap:12px}
#fareboard .fb-card-best{border-color:var(--blue);box-shadow:inset 3px 0 0 var(--blue)}
#fareboard .fb-card-main{display:flex;flex-direction:column;gap:5px;min-width:0}
#fareboard .fb-card-name{font-size:16px;line-height:1.2;font-weight:800;text-transform:uppercase;letter-spacing:-.2px}
#fareboard .fb-card-detail{font-size:10.5px;letter-spacing:.4px;color:var(--mid);line-height:1.5}
#fareboard .fb-card-side{display:flex;flex-direction:column;align-items:flex-end;gap:5px;flex-shrink:0;
text-align:right}
#fareboard .fb-card-total{font-size:20px;line-height:1.2;font-weight:800;letter-spacing:-.4px;
font-variant-numeric:tabular-nums}
#fareboard .fb-rank{font-size:10px;font-weight:600;color:var(--deep)}
#fareboard .fb-collecting{font-family:var(--mono);font-size:12px;letter-spacing:.5px;text-transform:uppercase;
color:var(--soft);font-weight:600}
#fareboard .fb-option{border-bottom:1px solid var(--rule)}
#fareboard .fb-option>summary{display:list-item;padding:14px 0;cursor:pointer;font-weight:800;
text-transform:uppercase;font-size:15px;letter-spacing:-.2px;color:var(--ink)}
#fareboard .fb-option>summary::marker{color:var(--deep);font-size:12px}
#fareboard .fb-option-row{display:inline-flex;justify-content:space-between;align-items:baseline;gap:12px;
width:calc(100% - 18px);vertical-align:top;padding-left:4px}
#fareboard .fb-option-name{flex:1;min-width:0}
#fareboard .fb-option-total{font-variant-numeric:tabular-nums;flex-shrink:0}
#fareboard .fb-flag{font-size:13px;color:var(--mid);background:var(--wash);padding:10px 12px;margin-bottom:6px}
#fareboard .fb-line{display:flex;justify-content:space-between;gap:12px;padding:12px 0;
border-top:1px solid rgba(20,22,25,.12)}
#fareboard .fb-line-main{display:flex;flex-direction:column;gap:4px;min-width:0}
#fareboard .fb-line-label{font-size:15px;font-weight:600}
#fareboard .fb-line-note{font-size:12.5px;color:var(--mid);line-height:1.4;overflow-wrap:anywhere}
#fareboard .fb-line-source{font-family:var(--mono);font-size:10px;letter-spacing:.4px;text-transform:uppercase;
color:var(--soft);overflow-wrap:anywhere}
#fareboard .fb-line-amount{font-size:16px;font-weight:800;flex-shrink:0;font-variant-numeric:tabular-nums}
#fareboard .fb-stale{color:var(--ink);font-weight:600;border-bottom:2px solid var(--blue)}
#fareboard .fb-sum{display:flex;justify-content:space-between;padding:12px 0 16px;font-weight:900;font-size:18px;
text-transform:uppercase;border-top:2px solid var(--ink);font-variant-numeric:tabular-nums}
#fareboard .fb-missing-head{font-size:13px;color:var(--mid);padding-top:10px;
border-top:1px solid rgba(20,22,25,.12)}
#fareboard .fb-missing{padding:6px 0 16px}
#fareboard .fb-missing li{font-size:13.5px;padding:3px 0 3px 16px;position:relative}
#fareboard .fb-missing li::before{content:"";position:absolute;left:0;top:11px;width:8px;height:2px;
background:var(--soft)}
#fareboard .fb-wait{background:var(--card);border:1px dashed rgba(20,22,25,.3);padding:28px 16px;display:flex;
flex-direction:column;align-items:center;gap:8px;text-align:center}
#fareboard .fb-wait-head{color:var(--deep);font-weight:600}
#fareboard .fb-wait-text{font-size:13px;color:var(--mid);line-height:1.45}
#fareboard .fb-trend{display:grid;grid-template-columns:1fr auto;gap:4px 12px;align-items:center;padding:12px 0;
border-bottom:1px solid rgba(20,22,25,.12)}
#fareboard .fb-trend-name{font-size:14px;font-weight:800;text-transform:uppercase;letter-spacing:-.2px}
#fareboard .fb-trend-text{grid-column:1/-1;color:var(--soft);font-size:10px}
#fareboard .fb-spark{display:block}
#fareboard .fb-notes-list{display:flex;flex-direction:column;gap:10px}
#fareboard .fb-notes-list li{padding:14px;background:var(--wash);font-size:13.5px;color:var(--mid)}
#fareboard .fb-steps{display:flex;flex-direction:column;gap:6px;counter-reset:fbstep}
#fareboard .fb-steps li{background:var(--card);border:1px solid var(--rule);padding:11px 12px 11px 42px;
position:relative;font-family:var(--mono);font-size:11px;letter-spacing:.4px;text-transform:uppercase;
counter-increment:fbstep;line-height:1.5}
#fareboard .fb-steps li::before{content:"0" counter(fbstep);position:absolute;left:12px;color:var(--deep);
font-weight:600}
#fareboard .fb-code{padding-top:12px}
#fareboard .fb-foot{border-top:1px solid var(--rule);padding:16px 20px;color:var(--mid);font-size:10.5px}
@media (min-width:600px){#fareboard .fb-bar,#fareboard .fb-brand,#fareboard .fb-hero,#fareboard .fb-section,#fareboard .fb-foot{padding-left:32px;
padding-right:32px}}
"""

# Only written into the page when the trip settings say 'web_fonts: true'.
FONTS_LINK = ('<link rel="stylesheet" href="https://fonts.googleapis.com/css2?'
              'family=Archivo:wght@400;600;800;900&amp;family=JetBrains+Mono:wght@400;500;600&amp;display=swap">')

# Rules for a named website theme, written into the page only when the trip
# settings name that theme. They reach outside the page's own box on purpose:
# they hide the title the theme prints above the page and close the gap the
# theme leaves there. They sit in this page's content, so no other page on
# the site is affected.
THEME_CSS = {
    "divi": ("#main-content h1.main_title,#main-content h1.entry-title{display:none}"
             # The theme keeps page content in a box narrower than the window and
             # off to one side. These let the page centre itself in the window.
             "#main-content .container{padding-top:0!important;width:100%!important;max-width:none!important}"
             "#main-content #left-area{width:100%!important;padding:0!important;float:none!important}"
             "#main-content .container::before{display:none}"),
}

STYLE = "<style>" + " ".join(CSS.split()) + "</style>"
