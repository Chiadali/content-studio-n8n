"""Builds workflow.json for the n8n hackathon brief (Substack / LinkedIn / Instagram content studio)."""
import json, re, sys, uuid
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
persona = (PROJECT / "persona.md").read_text()


def section(title):
    m = re.search(rf"## {title}[^\n]*\n(.*?)(?=\n## |\Z)", persona, re.S)
    return m.group(1).strip()


PROFILE = section(r"1\. Profile")
BUYER = section(r"2\. Buyer persona")
TONE = section(r"3\. Tone of voice")

V_HTTP, V_SET, V_CODE, V_MERGE, V_IF, V_SWITCH = 4.2, 3.4, 2, 3, 2.2, 3.2
V_CHAT_TRIGGER, V_CHAT = 1.3, 1.3

nodes, conns = [], {}


def nid():
    return str(uuid.uuid4())


def node(name, type_, version, pos, params, **extra):
    n = {"parameters": params, "id": nid(), "name": name, "type": type_, "typeVersion": version, "position": pos}
    n.update(extra)
    nodes.append(n)
    return name


def link(a, b, out=0, inp=0):
    main = conns.setdefault(a, {"main": []})["main"]
    while len(main) <= out:
        main.append([])
    main[out].append({"node": b, "type": "main", "index": inp})


def code(name, pos, js, each=False):
    p = {"jsCode": js.strip()}
    if each:
        p["mode"] = "runOnceForEachItem"
    return node(name, "n8n-nodes-base.code", V_CODE, pos, p)


CREDS = {
    "openAiApi": {"openAiApi": {"id": "", "name": "OpenAI"}},
    "supabaseApi": {"supabaseApi": {"id": "", "name": "Supabase"}},
}


def http(name, pos, url, cred, body, headers=None, timeout=None, method="POST", **extra):
    p = {"method": method, "url": url, "authentication": "predefinedCredentialType",
         "nodeCredentialType": cred, "sendBody": True}
    if headers:
        p["sendHeaders"] = True
        p["headerParameters"] = {"parameters": [{"name": k, "value": v} for k, v in headers.items()]}
    p.update(body)
    p["options"] = {"timeout": timeout} if timeout else {}
    return node(name, "n8n-nodes-base.httpRequest", V_HTTP, pos, p, credentials=CREDS[cred], **extra)


def json_body(expr):
    return {"specifyBody": "json", "jsonBody": "={{ JSON.stringify(" + expr + ") }}"}


def cond(left, right, op="equals", typ="string"):
    return {"options": {"caseSensitive": True, "leftValue": "", "typeValidation": "loose", "version": 2},
            "conditions": [{"id": nid(), "leftValue": left, "rightValue": right,
                            "operator": {"type": typ, "operation": op} if typ != "boolean" else {"type": "boolean", "operation": "true", "singleValue": True}}],
            "combinator": "and"}


CFG = "$('Config').first().json"
SUPA = "{{ " + CFG + ".supabase_url.replace(/\\/+$/, '') }}"

# Shared JS helpers -------------------------------------------------------------
READ_RESPONSE = r"""
// Reads the structured JSON returned by the OpenAI Responses API
function readResponse(r) {
  if (r.error) throw new Error('OpenAI: ' + (r.error.message || JSON.stringify(r.error)));
  const msg = (r.output || []).find(o => o.type === 'message');
  const t = msg && (msg.content || []).find(c => c.type === 'output_text');
  if (!t) throw new Error('OpenAI returned no text (status: ' + r.status + ', ' + JSON.stringify(r.incomplete_details || {}) + ')');
  return JSON.parse(t.text);
}
"""

# =========================== 1. CHAT INPUT =====================================
CHAT = node("Chat", "@n8n/n8n-nodes-langchain.chatTrigger", V_CHAT_TRIGGER, [0, 300], {
    "public": True,
    "mode": "hostedChat",
    "initialMessages": "Hi! 👋 Tell me what this week's content should be about (e.g. \"AI agents for startup marketing teams\" or \"this week's OpenAI and Google news, with a critical take on costs\").\n\nI'll research the latest news, draft 3 Substack newsletters, 3 LinkedIn posts and 3 Instagram posts with images, and wait for your approval.",
    "options": {"title": "Content Studio", "subtitle": "News → Substack · LinkedIn · Instagram",
                "inputPlaceholder": "What should we write about this week?", "responseMode": "responseNodes",
                "customCss": (PROJECT / "chat-theme.css").read_text()},
}, webhookId=nid())

CONFIG_VALUES = [
    ("supabase_url", "https://YOUR-PROJECT.supabase.co"),
    ("bucket", "content"),
    ("table", "content_items"),
    ("text_model", "gpt-6.1-sol"),
    ("reasoning_effort", "low"),
    ("news_days", "7"),
    ("max_news", "12"),
    ("image_model", "gpt-image-2.6-sunburst"),
    ("image_quality", "medium"),
    ("image_size", "1024x1024"),
    ("image_style", "modern tech illustration on a deep dark purple-black background (#0e0918) with a subtle dotted grid, vibrant pink-to-orange gradient accents (#ea4b71 to #ff9b5b) and touches of violet, glowing rounded node cards connected by thin lines, clean flat shapes, bold white sans-serif headline"),
    ("language", "English"),
    ("profile", PROFILE),
    ("buyer_persona", BUYER),
    ("tone_of_voice", TONE),
]
CONFIG = node("Config", "n8n-nodes-base.set", V_SET, [220, 300], {
    "assignments": {"assignments": [{"id": nid(), "name": k, "value": v, "type": "string"} for k, v in CONFIG_VALUES]},
    "includeOtherFields": True,
    "options": {},
})
link(CHAT, CONFIG)

# =========================== 2. NEWS RESEARCH ==================================
PLAN_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["topic", "angle", "news_query"],
    "properties": {
        "topic": {"type": "string", "description": "The topic in a few words"},
        "angle": {"type": "string", "description": "Specific angle or request from the user, empty string if none"},
        "news_query": {"type": "string", "description": "Google News search query in English, 2-5 words, no operators"},
    },
}
PLAN = http("Plan the search", [440, 300], "https://api.openai.com/v1/responses", "openAiApi", json_body("""{
  model: $json.text_model,
  reasoning: { effort: 'low' },
  instructions: 'The user wants social media content about a topic. Extract the topic, any specific angle they asked for, and write a short Google News search query (2-5 words, no operators) that finds the most relevant news of the past days on that topic. Prefer general terms to long phrases.',
  input: $json.chatInput,
  text: { format: { type: 'json_schema', name: 'research_plan', strict: true, schema: """ + json.dumps(PLAN_SCHEMA, indent=1) + """
  } }
}"""), timeout=120000)
link(CONFIG, PLAN)

RESEARCH_REQ = code("Build news search", [660, 300], READ_RESPONSE + r"""
const cfg = $('Config').first().json;
const plan = readResponse($input.first().json);
const slug = s => String(s).toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '')
  .replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 40);
const now = new Date().toISOString().slice(0, 16).replace(/[-:]/g, '').replace('T', '-');
const days = Number(cfg.news_days) || 7;
const feed = (hl, gl, ceid) =>
  `https://news.google.com/rss/search?q=${encodeURIComponent(plan.news_query + ' when:' + days + 'd')}&hl=${hl}&gl=${gl}&ceid=${ceid}`;
const base = { ...plan, run_id: `${now}-${slug(plan.topic)}` };
// Two English editions (US + UK) for wider coverage of sources
return [
  { json: { ...base, edition: 'US', url: feed('en-US', 'US', 'US:en') } },
  { json: { ...base, edition: 'UK', url: feed('en-GB', 'GB', 'GB:en') } },
];
""")
link(PLAN, RESEARCH_REQ)

RESEARCH = node("Search news (Google News)", "n8n-nodes-base.httpRequest", V_HTTP, [880, 300], {
    "url": "={{ $json.url }}",
    "options": {"response": {"response": {"responseFormat": "text", "outputPropertyName": "xml"}}},
}, alwaysOutputData=True, onError="continueRegularOutput")
link(RESEARCH_REQ, RESEARCH)

# =========================== 3. THREE WRITERS ==================================
SPECS = {
    "substack": """## Substack (newsletter)
- 450-650 words of markdown in body_markdown, without repeating the title.
- Sections with ##: "What happened", "Why it matters for your marketing team", "What you can do this week" (2-3 concrete steps).
- Specific, non-clickbait title (max 70 characters). One-sentence subtitle.""",
    "linkedin": """## LinkedIn
- 700-1300 characters. First line: a concrete fact that stops the scroll (max 12 words).
- Paragraphs of 1-2 sentences, lists with →, end with a real question to the reader.
- 3 hashtags in the hashtags field (without #), not in the text.""",
    "instagram": """## Instagram (single image post)
- image_text: max 6 words, it will be written large on the image.
- image_prompt: describes a square image that fits the story (scene, composition, mood). Do not describe the style or the text: they are added automatically. No real company logos, no recognizable real people.
- caption: 400-900 characters. Hook in the first line, 3-4 lines of value, final call to action (save or comment). Max 2 emoji.
- 5-8 hashtags in the hashtags field (without #). alt_text: a description of the image for people who can't see it.""",
}

ITEM = lambda props: {"type": "object", "additionalProperties": False, "required": list(props), "properties": props}
STR, TAGS, SRC = {"type": "string"}, {"type": "array", "items": {"type": "string"}}, {"type": "array", "items": {"type": "integer"}, "description": "Numbers [n] of the sources used"}
SCHEMAS = {
    "substack": ITEM({"title": STR, "subtitle": STR, "body_markdown": STR, "sources": SRC}),
    "linkedin": ITEM({"text": STR, "hashtags": TAGS, "sources": SRC}),
    "instagram": ITEM({"image_text": STR, "image_prompt": STR, "caption": STR, "hashtags": TAGS, "alt_text": STR, "sources": SRC}),
}
for p in SCHEMAS:
    SCHEMAS[p] = ITEM({"posts": {"type": "array", "description": "Exactly 3 posts", "items": SCHEMAS[p]}})

INSTRUCTIONS = r"""You are the ghostwriter of a professional. Write in ${cfg.language}.

# WHO WRITES
${cfg.profile}

# WHO READS (buyer persona)
${cfg.buyer_persona}

# TONE OF VOICE
${cfg.tone_of_voice}

# TASK
Using ONLY the numbered news headlines you receive, write exactly 3 ${platformName} posts.
- You only know the headlines, not the full articles: build each post on what a headline clearly states and on what it signals for the reader. Never add details (numbers, quotes, features, dates) that are not in the headlines. Where a specific detail would make the post stronger, leave a placeholder like [check in the article: pricing].
- Write with confidence, like an expert commenting on the news. NEVER mention headlines, sources, articles or what they do or don't say ("the headline doesn't tell us…", "this isn't a verdict on…", "according to the headline"), and don't add disclaimers about your own examples ("that is a proposed test", "not a claim about the product"): just say what you would do. If something is uncertain, leave it out or use a placeholder; the placeholders are the only trace of what needs checking.
- Name the company or the news naturally ("Unsiloed AI just raised $7.5M…"), as you would in a post.
- The 3 posts take 3 different angles: (1) the news explained simply, (2) what it means in practice for a team like the buyer persona's, (3) an opinion, a limit or a risk worth knowing. Use different stories when possible.
- Never invent facts, numbers, quotes or personal experiences. In "sources" put the numbers [n] of the sources you used.
- When a personal experience would help, write a placeholder in square brackets that the author will fill in, for example [add here when you tried X].

${spec}"""

WRITERS = code("Prepare 3 writers", [1100, 300], r"""
const cfg = $('Config').first().json;
const req = $('Build news search').first().json;

// Reads the two feeds, alternates them in Google News relevance order, removes duplicates
const decode = t => String(t || '').replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g, '$1')
  .replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#39;/g, "'").trim();
const field = (x, tag) => { const m = x.match(new RegExp(`<${tag}[^>]*>([\\s\\S]*?)</${tag}>`)); return m ? decode(m[1]) : ''; };
const groups = $input.all().map(it => (String(it.json.xml || '').match(/<item>[\s\S]*?<\/item>/g) || [])
  .map(x => ({ title: field(x, 'title'), url: field(x, 'link'), date: field(x, 'pubDate') }))
  .filter(n => n.title && n.url && !/ - (YouTube|TikTok|Facebook|Instagram)$/i.test(n.title)));  // no video/social posts as sources
const seen = new Set();
const news = [];
for (let i = 0; groups.some(g => i < g.length); i++) {
  for (const g of groups) {
    const n = g[i];
    if (!n) continue;
    const key = n.title.toLowerCase().replace(/\s+-\s+[^-]+$/, '').trim();
    if (seen.has(key)) continue;
    seen.add(key);
    news.push(n);
  }
}
const top = news.slice(0, Number(cfg.max_news) || 12);
if (!top.length) throw new Error(`No news found for "${req.news_query}" in the last ${cfg.news_days} days. Try a broader topic.`);

const sources = top.map((n, i) => ({ n: i + 1, title: n.title, url: n.url,
  date: n.date ? new Date(n.date).toISOString().slice(0, 10) : '' }));
const briefing = sources.map(s => `[${s.n}] ${s.title} (${s.date})`).join('\n');
const sourceList = sources.map(s => `[${s.n}] ${s.url}`).join('\n');

const specs = """ + json.dumps(SPECS) + r""";
const schemas = """ + json.dumps(SCHEMAS) + r""";
const names = { substack: 'Substack', linkedin: 'LinkedIn', instagram: 'Instagram' };
const input = `User request: ${$('Chat').first().json.chatInput}\nTopic: ${req.topic}\nAngle: ${req.angle || 'none'}\n\nNEWS HEADLINES (past ${cfg.news_days} days, most relevant first):\n${briefing}\n\nLINKS:\n${sourceList}`;

return ['substack', 'linkedin', 'instagram'].map(platform => {
  const platformName = names[platform];
  const spec = specs[platform];
  return { json: {
    platform,
    run_id: req.run_id,
    topic: req.topic,
    briefing,
    sources,
    body: {
      model: cfg.text_model,
      reasoning: { effort: cfg.reasoning_effort },
      max_output_tokens: 20000,
      instructions: `""" + INSTRUCTIONS.replace("`", "\\`") + r"""`,
      input,
      text: { format: { type: 'json_schema', name: `${platform}_drafts`, strict: true, schema: schemas[platform] } },
    },
  } };
});
""")
link(RESEARCH, WRITERS)

LOG_RUN = http("Save run to Supabase", [1320, 120],
               "=" + SUPA + "/rest/v1/content_runs?on_conflict=run_id", "supabaseApi",
               json_body("""{
  run_id: $json.run_id,
  request: $('Chat').first().json.chatInput,
  topic: $json.topic,
  angle: $('Build news search').first().json.angle,
  research: $json.briefing,
  sources: $json.sources
}"""), headers={"Prefer": "resolution=merge-duplicates,return=minimal"}, executeOnce=True)
link(WRITERS, LOG_RUN)

WRITE = http("Write drafts (3 parallel calls)", [1320, 300], "https://api.openai.com/v1/responses", "openAiApi",
             json_body("$json.body"), timeout=600000)
link(WRITERS, WRITE)

ASSEMBLE = code("Assemble 9 drafts", [1540, 300], READ_RESPONSE + r"""
const writers = $('Prepare 3 writers').all().map(i => i.json);
const out = [];
$input.all().forEach((it, k) => {
  const w = writers[k];
  const posts = (readResponse(it.json).posts || []).slice(0, 3);
  if (posts.length < 3) throw new Error(`Only ${posts.length} ${w.platform} drafts came back. Try again.`);
  const src = ids => (ids || []).map(n => w.sources[n - 1]).filter(Boolean).map(s => ({ title: s.title, url: s.url }));
  posts.forEach((p, i) => {
    const d = {
      id: `${w.run_id}-${w.platform}-${i + 1}`, run_id: w.run_id, topic: w.topic, platform: w.platform, n: i + 1,
      title: '', subtitle: '', body: '', hashtags: [], image_text: '', image_prompt: '', alt_text: '', image_url: '',
      sources: src(p.sources), revision: 0, needs_image: false, note: '', history: [],
    };
    if (w.platform === 'substack') Object.assign(d, { title: p.title, subtitle: p.subtitle, body: p.body_markdown });
    if (w.platform === 'linkedin') Object.assign(d, { title: p.text.split('\n').find(l => l.trim()).trim().slice(0, 90), body: p.text, hashtags: p.hashtags });
    if (w.platform === 'instagram') Object.assign(d, { title: p.image_text, body: p.caption, hashtags: p.hashtags,
      image_text: p.image_text, image_prompt: p.image_prompt, alt_text: p.alt_text, needs_image: true });
    out.push({ json: d });
  });
});
return out;
""")
link(WRITE, ASSEMBLE)

# =========================== 4. IMAGES → PUBLIC STORAGE ========================
NEEDS_IMG = node("Needs a new image?", "n8n-nodes-base.if", V_IF, [1780, 300], {
    "conditions": cond("={{ $json.needs_image }}", "", typ="boolean"), "options": {}})
link(ASSEMBLE, NEEDS_IMG)

GEN_IMG = http("Generate image", [2000, 160], "https://api.openai.com/v1/images/generations", "openAiApi", json_body("""{
  model: """ + CFG + """.image_model,
  prompt: $json.image_prompt + '\\n\\nStyle: ' + """ + CFG + """.image_style + '.\\nWrite exactly this headline on the image, large and legible: "' + $json.image_text + '". No real company logos, no recognizable real people.',
  size: """ + CFG + """.image_size,
  quality: """ + CFG + """.image_quality,
  n: 1
}"""), timeout=300000)
link(NEEDS_IMG, GEN_IMG, out=0)

TO_FILE = code("Image to file", [2220, 160], r"""
const draft = $('Needs a new image?').item.json;
const b64 = $json.data && $json.data[0] && $json.data[0].b64_json;
if (!b64) throw new Error('OpenAI returned no image: ' + JSON.stringify($json).slice(0, 300));
const file = `instagram-${draft.n}-v${draft.revision}.png`;
return {
  json: { ...draft, file },
  binary: { data: { data: b64, mimeType: 'image/png', fileName: file, fileExtension: 'png' } },
};
""", each=True)
link(GEN_IMG, TO_FILE)

UP_IMG = http("Upload image to Supabase", [2440, 160],
              "=" + SUPA + "/storage/v1/object/{{ " + CFG + ".bucket }}/{{ $json.run_id }}/{{ $json.file }}",
              "supabaseApi", {"contentType": "binaryData", "inputDataFieldName": "data"},
              headers={"Content-Type": "image/png", "x-upsert": "true"})
link(TO_FILE, UP_IMG)

ADD_URL = code("Add public image URL", [2660, 160], r"""
const cfg = $('Config').first().json;
const d = $('Image to file').item.json;
const { file, ...draft } = d;
return { json: { ...draft, needs_image: false,
  image_url: `${cfg.supabase_url.replace(/\/+$/, '')}/storage/v1/object/public/${cfg.bucket}/${d.run_id}/${file}` } };
""", each=True)
link(UP_IMG, ADD_URL)

MERGE = node("All drafts ready", "n8n-nodes-base.merge", V_MERGE, [2880, 300], {})
link(ADD_URL, MERGE, inp=0)
link(NEEDS_IMG, MERGE, out=1, inp=1)

# =========================== 5. HUMAN REVIEW IN CHAT ===========================
COLLECT = code("Collect drafts", [3100, 300], r"""
const order = { substack: 0, linkedin: 1, instagram: 2 };
const drafts = $input.all().map(i => i.json).filter(d => d.id)
  .sort((a, b) => order[a.platform] - order[b.platform] || a.n - b.n);
if (drafts.length !== 9) throw new Error(`Expected 9 drafts, got ${drafts.length}`);
const { note, history, topic } = drafts[0];

const tags = h => (h || []).map(x => '#' + String(x).replace(/^#/, '').replace(/\s+/g, '')).join(' ');
const srcs = s => (s || []).map(x => `[${x.title}](${x.url})`).join(' · ');
const rev = d => d.revision ? ` _(v${d.revision + 1})_` : '';
const br = t => String(t || '').replace(/([^\n])\n(?!\n)/g, '$1  \n');  // keep single line breaks (LinkedIn/Instagram style)
let m = note ? `💬 ${note}\n\n` : '';
m += `# 📝 Drafts for review: ${topic}\n\n## 📰 Substack\n\n`;
for (const d of drafts.filter(x => x.platform === 'substack'))
  m += `### Substack ${d.n}: ${d.title}${rev(d)}\n*${d.subtitle}*\n\n${d.body.replace(/^#{1,3} /gm, '#### ')}\n\nSources: ${srcs(d.sources)}\n\n---\n\n`;
m += `## 💼 LinkedIn\n\n`;
for (const d of drafts.filter(x => x.platform === 'linkedin'))
  m += `### LinkedIn ${d.n}${rev(d)}\n${br(d.body)}\n\n${tags(d.hashtags)}\n\nSources: ${srcs(d.sources)}\n\n---\n\n`;
m += `## 📸 Instagram\n\n`;
for (const d of drafts.filter(x => x.platform === 'instagram'))
  m += `### Instagram ${d.n}${rev(d)}\n![${d.alt_text}](${d.image_url})\n[Open image](${d.image_url})\n\n${br(d.body)}\n\n${tags(d.hashtags)}\n\nSources: ${srcs(d.sources)}\n\n---\n\n`;
m += `**What next?** Reply **approve** to approve everything, **cancel** to discard, or tell me what to change, e.g. _"make LinkedIn 2 shorter and more provocative"_ or _"new image for Instagram 3, darker"_.`;

const rows = drafts.map(d => ({
  id: d.id, run_id: d.run_id, topic: d.topic, platform: d.platform, n: d.n, title: d.title, subtitle: d.subtitle,
  body: d.body, hashtags: d.hashtags, image_text: d.image_text, image_prompt: d.image_prompt, alt_text: d.alt_text,
  image_url: d.image_url || null, sources: d.sources, revision: d.revision, status: 'draft',
  feedback_history: history, updated_at: new Date().toISOString(),
}));
return [{ json: { run_id: drafts[0].run_id, topic, drafts, history, rows, message: m } }];
""")
link(MERGE, COLLECT)

SAVE_DRAFTS = http("Save drafts to Supabase", [3320, 300],
                   "=" + SUPA + "/rest/v1/{{ " + CFG + ".table }}?on_conflict=id", "supabaseApi",
                   json_body("$json.rows"), headers={"Prefer": "resolution=merge-duplicates,return=minimal"})
link(COLLECT, SAVE_DRAFTS)

REVIEW = node("Review in chat", "@n8n/n8n-nodes-langchain.chat", V_CHAT, [3540, 300], {
    "operation": "sendAndWait",
    "message": "={{ $('Collect drafts').first().json.message }}",
    "responseType": "freeTextChat",
    "options": {},
}, webhookId=nid())
link(SAVE_DRAFTS, REVIEW)

REPLY_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["action", "message_to_user", "updates"],
    "properties": {
        "action": {"type": "string", "enum": ["approve", "revise", "cancel"]},
        "message_to_user": {"type": "string", "description": "Short reply to the user: what you changed, or the answer to their question"},
        "updates": {"type": "array", "description": "Only the drafts that change, each with ALL its fields (copy the unchanged ones as they are)", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["id", "title", "subtitle", "body", "hashtags", "image_text", "image_prompt", "alt_text", "new_image"],
            "properties": {
                "id": STR, "title": STR, "subtitle": STR, "body": STR, "hashtags": TAGS,
                "image_text": STR, "image_prompt": STR, "alt_text": STR,
                "new_image": {"type": "boolean", "description": "true only for Instagram drafts whose image must be regenerated"},
            }}},
    },
}
REPLY_REQ = code("Prepare reply analysis", [3760, 300], r"""
const cfg = $('Config').first().json;
const state = $('Collect drafts').first().json;
const reply = $json.chatInput || '';
const drafts = state.drafts.map(d => ({ id: d.id, platform: d.platform, n: d.n, title: d.title, subtitle: d.subtitle,
  body: d.body, hashtags: d.hashtags, image_text: d.image_text, image_prompt: d.image_prompt, alt_text: d.alt_text }));
const history = (state.history || []).map((h, i) => `${i + 1}. User: ${h.user}\n   You: ${h.note}`).join('\n') || 'none';
return [{ json: { reply, body: {
  model: cfg.text_model,
  reasoning: { effort: cfg.reasoning_effort },
  max_output_tokens: 20000,
  instructions: `You are the editor of a content studio. The user is reviewing 9 drafts (ids like ...-linkedin-2 mean "LinkedIn 2").
Decide the action from the user's latest message:
- "approve": the user approves everything as it is (e.g. "approve", "ok", "looks good, publish").
- "cancel": the user wants to discard everything.
- "revise": anything else. Apply the requested changes and return in "updates" only the drafts that change, with all their fields. If the user only asks a question, answer it in message_to_user and return no updates.
Keep the tone of voice and the facts of the drafts: never invent facts or numbers, and never mention headlines, sources or disclaimers in the text. Set new_image true only when the user asks to change an Instagram image or its image_text changes; in that case also rewrite image_prompt.
Write message_to_user in ${cfg.language}, in one or two sentences.

TONE OF VOICE:
${cfg.tone_of_voice}

PREVIOUS REQUESTS IN THIS SESSION:
${history}`,
  input: `CURRENT DRAFTS:\n${JSON.stringify(drafts, null, 1)}\n\nUSER'S LATEST MESSAGE:\n${reply}`,
  text: { format: { type: 'json_schema', name: 'review_reply', strict: true, schema: """ + json.dumps(REPLY_SCHEMA) + r""" } },
} } }];
""")
link(REVIEW, REPLY_REQ)

UNDERSTAND = http("Understand reply", [3980, 300], "https://api.openai.com/v1/responses", "openAiApi",
                  json_body("$json.body"), timeout=600000)
link(REPLY_REQ, UNDERSTAND)

APPLY = code("Apply reply", [4200, 300], READ_RESPONSE + r"""
const state = $('Collect drafts').first().json;
const reply = $('Prepare reply analysis').first().json.reply;
const r = readResponse($input.first().json);
const byId = Object.fromEntries((r.updates || []).map(u => [u.id, u]));
const history = [...(state.history || []), { user: reply, note: r.message_to_user }];

if (r.action !== 'revise') {
  return [{ json: { action: r.action, note: r.message_to_user, run_id: state.run_id, topic: state.topic, drafts: state.drafts, history } }];
}
return state.drafts.map(d => {
  const u = byId[d.id];
  const next = { ...d, note: r.message_to_user, history, action: 'revise', needs_image: false };
  if (u) {
    Object.assign(next, { title: u.title || d.title, subtitle: u.subtitle, body: u.body, hashtags: u.hashtags,
      image_text: u.image_text, image_prompt: u.image_prompt || d.image_prompt, alt_text: u.alt_text, revision: d.revision + 1 });
    if (d.platform === 'linkedin') next.title = u.body.split('\n').find(l => l.trim()).trim().slice(0, 90);
    if (d.platform === 'instagram') { next.title = u.image_text; next.needs_image = !!u.new_image; }
  }
  return { json: next };
});
""")
link(UNDERSTAND, APPLY)

ROUTE = node("Approve, revise or cancel?", "n8n-nodes-base.switch", V_SWITCH, [4420, 300], {
    "rules": {"values": [
        {"conditions": cond("={{ $json.action }}", "revise"), "renameOutput": True, "outputKey": "revise"},
        {"conditions": cond("={{ $json.action }}", "approve"), "renameOutput": True, "outputKey": "approve"},
        {"conditions": cond("={{ $json.action }}", "cancel"), "renameOutput": True, "outputKey": "cancel"},
    ]},
    "options": {},
})
link(APPLY, ROUTE)
link(ROUTE, NEEDS_IMG, out=0)  # revise → back into the loop

# =========================== 6. APPROVE / CANCEL ===============================
APPROVED = code("Mark approved", [4640, 140], r"""
const cfg = $('Config').first().json;
const s = $input.first().json;
const now = new Date().toISOString();
const base = `${cfg.supabase_url.replace(/\/+$/, '')}/storage/v1/object/public/${cfg.bucket}/${s.run_id}`;
const tags = h => (h || []).map(x => '#' + String(x).replace(/^#/, '')).join(' ');
const srcs = x => (x || []).map(y => `- [${y.title}](${y.url})`).join('\n');
const names = { substack: 'Substack', linkedin: 'LinkedIn', instagram: 'Instagram' };

let pack = `# Approved content: ${s.topic}\n\nRun: ${s.run_id} · approved ${now}\n\n`;
for (const d of s.drafts) {
  pack += `---\n\n## ${names[d.platform]} ${d.n}${d.title && d.platform === 'substack' ? ': ' + d.title : ''}\n\n`;
  if (d.subtitle) pack += `*${d.subtitle}*\n\n`;
  if (d.image_url) pack += `Image: ${d.image_url}\nImage text: ${d.image_text}\nAlt text: ${d.alt_text}\n\n`;
  pack += `${d.body}\n\n${tags(d.hashtags)}\n\nSources:\n${srcs(d.sources)}\n\n`;
}
const patch = { status: 'approved', approved_at: now, updated_at: now, feedback_history: s.history };
const message = `✅ **Approved!** The 9 pieces are saved in Supabase (table \`${cfg.table}\`, status \`approved\`).\n\n` +
  `📦 [Open the public content pack](${base}/approved-pack.md)\n\n` +
  `🖼️ Images: ` + s.drafts.filter(d => d.image_url).map(d => `[Instagram ${d.n}](${d.image_url})`).join(' · ') +
  `\n\nSend me a new topic whenever you want the next batch.`;
return [{ json: { run_id: s.run_id, patch, pack, message } }];
""")
link(ROUTE, APPROVED, out=1)

SAVE_APPROVED = http("Save approval to Supabase", [4860, 140],
                     "=" + SUPA + "/rest/v1/{{ " + CFG + ".table }}?run_id=eq.{{ $json.run_id }}", "supabaseApi",
                     json_body("$json.patch"), headers={"Prefer": "return=minimal"}, method="PATCH")
link(APPROVED, SAVE_APPROVED)

UP_PACK = http("Upload public pack", [5080, 140],
               "=" + SUPA + "/storage/v1/object/{{ " + CFG + ".bucket }}/{{ $('Mark approved').first().json.run_id }}/approved-pack.md",
               "supabaseApi", {"contentType": "raw", "rawContentType": "text/plain; charset=utf-8",
                               "body": "={{ $('Mark approved').first().json.pack }}"},
               headers={"x-upsert": "true"})
link(SAVE_APPROVED, UP_PACK)

DONE = node("Send links", "@n8n/n8n-nodes-langchain.chat", V_CHAT, [5300, 140], {
    "operation": "send", "message": "={{ $('Mark approved').first().json.message }}", "options": {}})
link(UP_PACK, DONE)

CANCELLED = code("Mark cancelled", [4640, 460], r"""
const s = $input.first().json;
const now = new Date().toISOString();
return [{ json: { run_id: s.run_id, patch: { status: 'rejected', updated_at: now, feedback_history: s.history } } }];
""")
link(ROUTE, CANCELLED, out=2)

SAVE_CANCEL = http("Save rejection to Supabase", [4860, 460],
                   "=" + SUPA + "/rest/v1/{{ " + CFG + ".table }}?run_id=eq.{{ $json.run_id }}", "supabaseApi",
                   json_body("$json.patch"), headers={"Prefer": "return=minimal"}, method="PATCH")
link(CANCELLED, SAVE_CANCEL)

BYE = node("Confirm discard", "@n8n/n8n-nodes-langchain.chat", V_CHAT, [5080, 460], {
    "operation": "send",
    "message": "🗑️ Discarded. The drafts stay in Supabase with status `rejected`. Send me a new topic to start again.",
    "options": {}})
link(SAVE_CANCEL, BYE)

# =========================== Sticky notes ======================================
def note(text, pos, w, h, color):
    node("Note " + str(len(nodes)), "n8n-nodes-base.stickyNote", 1, pos, {"content": text, "width": w, "height": h, "color": color})

note("## 1 · Chat input\nThe user types a topic in the public chat. **Config** holds the profile, buyer persona, tone of voice and settings: it's the only node to customise.",
     [-80, -120], 440, 720, 4)
note("## 2 · Automatic news research\nOpenAI turns the request into a search query. **Google News** (RSS, free, no key) returns the past week's news from the US and UK editions; the two feeds are alternated in relevance order, without duplicates, up to 12 headlines. The run is logged in `content_runs`.",
     [380, -120], 640, 720, 5)
note("## 3 · 3 posts per platform\nThree **parallel** OpenAI calls (one per platform, structured JSON output) write 3 Substack newsletters, 3 LinkedIn posts and 3 Instagram posts, each citing its sources.",
     [1040, -120], 640, 720, 6)
note("## 4 · Public asset storage\nInstagram images are generated with OpenAI and uploaded to a **public Supabase Storage bucket**. On revisions only the images that changed are regenerated.",
     [1700, -120], 1300, 720, 3)
note("## 5 · Human in the loop\nThe 9 drafts are saved to Supabase (`content_items`, status `draft`) and shown **in full in the chat**. The workflow waits: you approve, cancel, or ask for changes. Every request is remembered for the session, and revisions loop back until you approve.",
     [3020, -120], 1520, 720, 2)
note("## 6 · Approve → publish assets\nApproved rows get status `approved` (publicly readable) and a public content pack is uploaded to the bucket.",
     [4560, -120], 880, 720, 7)

wf = {"name": "Content Studio · News → Substack, LinkedIn, Instagram", "nodes": nodes, "connections": conns,
      "settings": {"executionOrder": "v1"}, "pinData": {}, "meta": {"templateCredsSetupCompleted": False}}
out = Path(sys.argv[1]) if len(sys.argv) > 1 else PROJECT / "workflow.json"
out.write_text(json.dumps(wf, ensure_ascii=False, indent=2))
print("wrote", out, len(nodes), "nodes")
