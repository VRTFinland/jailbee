---
name: jailbee-artifact
description: Create or link a local HTML artifact (such as an interactive mockup or report) from a JailBee transcript to the web dashboard's preview.
---

# Local HTML artifacts

1. In the container, create a fresh directory for this artifact:
   `mktemp -d "${TMPDIR:-/tmp}/jailbee-artifact.XXXXXXXX"`. No checkout or
   repository-specific scratch directory is needed. Put only files intended
   for this preview there; leave secrets and unrelated files out.
2. Write a UTF-8 HTML entry point such as `index.html`. For a self-contained
   preview, include CSS and classic JavaScript in the HTML:

   ```html
   <button id="demo">Try it</button>
   <style>button { padding: .5rem 1rem; }</style>
   <script>
   document.getElementById('demo').onclick = event => {
     event.currentTarget.textContent = 'It works';
   };
   </script>
   ```

   For a multi-file preview, make links relative to the document or stylesheet
   that owns them. Keep the entry point at the root of the artifact directory:

   ```html
   <link rel="stylesheet" href="assets/demo.css">
   <img src="assets/diagram.png" alt="Demo flow">
   <script src="assets/demo.js" defer></script>
   ```

   A font at `assets/fonts/demo.woff2` is referenced from `assets/demo.css`
   as `url("fonts/demo.woff2")`. Use small, directly referenced local assets.
   Avoid symlinks, CDN references, module imports and runtime requests; embed
   small JSON as document data instead of fetching it. Classic scripts are on
   by default; turn off **Run scripts in HTML previews** in dashboard Settings
   to review without JavaScript. Both modes work on plain HTTP LAN dashboards
   with the same preview sandbox as HTTPS; use HTTPS for transport protection.
3. Link the entry point in your reply using its actual absolute container path:
   `[Open the demo](artifact:/tmp/jailbee-artifact.ABC12345/index.html)`.
   A relative `artifact:` target resolves from the session's working directory.
   An ordinary HTML file link opens Source instead. No command or upload is
   needed for a live preview.
4. For a multi-file artifact under active editing, finish all the writes before
   running `jb artifact update /actual/path/to/index.html`. Paste the printed
   Markdown link; it is the same `artifact:` link as above. Updates cap both
   the total source bytes and the rendered preview at 2 MiB; a stricter remote
   file policy still applies. Once published, Preview reads the last successful
   revision, not the files mid-edit. Run the
   command again when the next version is ready. Open previews follow successful
   changes automatically; a refresh may reset the artifact's JavaScript state.
   If publishing fails, fix the reported problem and retry. Keep the entry,
   referenced files and private revision sidecar readable while the user reviews
   the artifact. Preview checks access to the original files without using their
   current contents. Nothing is uploaded or archived by the host.

   Published revisions, temporary files and persistent per-entry lock files are
   named `.jailbee-artifact-*` next to the entry point. They can contain copies
   of ignored source files. In a Git working tree, publishing tries to add this
   pattern to the local Git `info/exclude` without changing tracked ignore rules.
   If Git exclusion fails, publication still succeeds and prints a warning;
   check what you stage. Already tracked sidecars are not untracked automatically,
   and force-adding ignored files can still include them. If the
   entry is renamed or deleted, its old sidecar and lock remain until manually
   removed; do not remove a lock while an update might be running. Re-publish a
   renamed entry to create its new revision.
