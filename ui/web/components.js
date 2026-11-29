import { createIcons, icons, marked, DOMPurify } from "./vendor.js";

export const $ = (id) => document.getElementById(id);
export const icon = (name) => `<i data-lucide="${name}"></i>`;
export const refreshIcons = () => createIcons({ icons });
export const escape = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[char]);

export function markdown(value) {
  return DOMPurify.sanitize(marked.parse(String(value ?? ""), { gfm: true }), {
    FORBID_TAGS: ["img", "form", "style", "input", "button", "video", "audio", "iframe"],
  });
}

export function button(label, glyph, action, value = "", css = "ghost-button") {
  return `<button type="button" class="${css}" data-action="${action}" data-value="${escape(value)}">${icon(glyph)} ${escape(label)}</button>`;
}

export function iconButton(label, glyph, action, value = "") {
  return `<button type="button" class="icon-button" data-action="${action}" data-value="${escape(value)}" aria-label="${escape(label)}" title="${escape(label)}">${icon(glyph)}</button>`;
}

export function empty(glyph, title, detail) {
  return `<div class="empty">${icon(glyph)}<h2>${escape(title)}</h2><p>${escape(detail)}</p></div>`;
}

export function date(value) {
  if (!value) return "";
  return new Intl.DateTimeFormat(undefined, { year: "numeric", month: "short", day: "numeric" }).format(new Date(value));
}

export const documentTypes = {
  master_cv: "Master CV",
  cv: "Tailored CV",
  cover_letter: "Cover letter",
};

export const sources = {
  tanitjobs: "Tanitjobs",
  keejob: "Keejob",
  weworkremotely: "We Work Remotely",
};

export function documentCard(doc) {
  return `<article class="card">
    <div class="card-title"><div><h2>${escape(doc.name)}</h2><span class="pill">${documentTypes[doc.type] ?? "Document"}</span></div>${icon("file-text")}</div>
    <p>${escape([date(doc.created), doc.job].filter(Boolean).join(" / "))}</p>
    <div class="card-actions">
      ${button("Preview", "eye", "preview", doc.id)}
      <a class="ghost-button" href="/career/api/documents/${encodeURIComponent(doc.id)}/download">${icon("download")} Download</a>
      ${doc.type === "master_cv" ? button("Use in chat", "paperclip", "use-cv", doc.id) : ""}
      ${iconButton("Delete document", "trash-2", "delete-document", doc.id)}
    </div></article>`;
}

export function jobCard(job, selected = false) {
  const tags = [sources[job.site] ?? job.site, job.location, job.employment_type].filter(Boolean);
  const score = job.match?.score;
  const url = /^https:\/\//i.test(job.url ?? "") ? escape(job.url) : "";
  return `<article class="card">
    <div class="card-title"><div><h3>${escape(job.title)}</h3>${job.company ? `<p>${escape(job.company)}</p>` : ""}</div>
      ${iconButton(job.saved ? "Unsave job" : "Save job", job.saved ? "bookmark-check" : "bookmark", "save-job", job.id)}
    </div>
    <div class="card-meta">${tags.map((tag) => `<span>${escape(tag)}</span>`).join("")}
      ${Number.isFinite(score) ? `<span class="positive">${Math.round(score * 100)}% match</span>` : ""}
      ${selected ? '<span class="pill selected">Selected</span>' : ""}
    </div>
    ${job.snippet ? `<p>${escape(job.snippet)}</p>` : ""}
    <div class="card-actions">
      ${selected ? "" : button("Select", "check", "select-job", job.id)}
      ${button("Analyze", "scan-line", "analyze-job", job.id)}
      ${button("Tailor CV", "file-pen-line", "tailor-job", job.id)}
      ${url ? `<a class="ghost-button" href="${url}" target="_blank" rel="noopener noreferrer">${icon("external-link")} Original</a>` : ""}
    </div></article>`;
}

export function matchCard(event) {
  const { matched, missing, score } = event.matching;
  const percent = Number.isFinite(score) ? Math.round(score * 100) : null;
  const skills = (items, match) => items.length
    ? `<div class="skill-chips">${items.map((item) => `<span${match ? ' class="positive"' : ""}>${escape(item)}</span>`).join("")}</div>`
    : '<p>None identified.</p>';
  return `<article class="card match-card"><h2>Skill match</h2><p>${escape(event.job.title)}</p>
    ${percent === null ? "<p>The posting did not contain a usable list of requirements.</p>" :
    `<span class="match-score">${percent}%</span><progress value="${percent}" max="100" aria-label="Compatibility"></progress>`}
    <h3>Matching skills</h3>${skills(matched, true)}
    <h3>Missing skills</h3>${skills(missing, false)}
    <h3>Recommendations</h3>
    <p>${missing.length ? "Review the missing requirements and add only skills you can substantiate." :
    percent === null ? "Review the full posting and compare it with your experience." : "Prioritize the matched skills and support them with examples from your experience."}</p></article>`;
}
