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
   small JSON as document data instead of fetching it. The user can turn off
   script execution in dashboard settings.
3. Link the entry point in your reply using its actual absolute container path:
   `[Open the demo](artifact:/tmp/jailbee-artifact.ABC12345/index.html)`.
   A relative `artifact:` target resolves from the session's working directory.
   An ordinary HTML file link opens Source instead. No publication or upload is
   needed. Keep the files in place while the user reviews them; links depend on
   the live container and stop working when the underlying files disappear.
