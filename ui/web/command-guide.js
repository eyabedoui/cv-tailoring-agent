import { escape } from "./components.js";

const commands = [
  ["/jobs Python developer", "Search Tanitjobs, Keejob, and We Work Remotely. Replace the example keywords, then select a result."],
  ["/match", "Compare your uploaded CV with the selected job and see matching and missing skills."],
  ["/generate cv", "Create a tailored CV draft for the selected job."],
  ["/generate letter", "Create a cover letter draft. /generate cover_letter also works."],
  ["/files", "List and preview drafts generated in the current conversation."],
  ["/status", "Check the selected job, whether a CV is uploaded, and the session's step count."],
  ["/submit", "Review your simulated application after both drafts are ready. Submission requires explicit approval."],
  ["/new", "Start a new conversation."],
];

export function renderCommandGuide() {
  const entries = commands.map(([command, description]) =>
    `<dt><code>${escape(command)}</code></dt><dd>${escape(description)}</dd>`
  ).join("");

  return `<section class="card command-guide">
    <h2>Slash commands</h2>
    <dl>${entries}</dl>
    <h2>Typical workflow</h2>
    <ol>
      <li>Upload your CV using the attachment button.</li>
      <li>Run <code>/jobs data analyst</code> and select a result.</li>
      <li>Run <code>/match</code>, then <code>/generate cv</code> and <code>/generate letter</code>.</li>
      <li>Review both drafts. Use <code>/submit</code> when you're ready to review the simulated application for approval.</li>
    </ol>
    <p>To revise a draft, type <strong>Make the cover letter shorter.</strong></p>
  </section>`;
}
