# One remote policy model for every remote transport

The remote permission settings were shaped for SSH. They lived in `remote.ssh`, and child processes carried SSH-named session markers. They now form a transport-agnostic remote policy:

- commands;
- host restriction;
- repo visibility;
- mounts;
- orchestration;
- network unlock;
- files;
- RDP.

`remote.ssh` and `remote.web` each hold their own instance, checked by the same code. Child processes carry a transport-neutral remote-session marker plus the transport's name.

All authenticated SSH keys and all logged-in web devices have the same rights within their transport. `remote.web` has the same policy defaults as `remote.ssh` and always restricts the host. See #110. (It first defaulted to the most restrictive policy; before the web dashboard's first release that was changed so the transports share one set of defaults and cannot drift.)

## Considered options

- **Make the web dashboard reuse `remote.ssh` directly.** Rejected. You may well want the web, which is reachable from a browser over the internet, to be stricter than SSH.
- **Give the web a separate, web-specific permission model.** Rejected. Two models drift, and a dashboard menu entry must be offered exactly when its command would pass, which is easiest with one check.

## Consequences

- The YAML keys of `remote.ssh` are unchanged, so no config migration is needed.
- SSH-only behaviour, such as waypipe, gpg and console hardening, keys off the transport name.
- Web menus and the state-service action host apply `remote.web` independently:
  hiding a menu item is presentation, not authorization. Web actions never accept
  a browser-supplied command line or working directory, and attach-style commands
  and host editors are absent even when the command policy otherwise allows them.
  `agent open` is not a generic web menu item either; the sessions list's New
  session and Resume send a dedicated request (container, runner, session id),
  from which the server builds the command line and checks it the same way.
- Unset `agent_chat` follows `commands.mode`: disabled commands disable chat, and
  other command modes enable it. An explicit boolean overrides that derivation.
  Both default policies therefore enable chat.
