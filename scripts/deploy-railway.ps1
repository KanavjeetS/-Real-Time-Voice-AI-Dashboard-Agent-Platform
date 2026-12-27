# Intentionally disabled: the historical shortcut could deploy to an existing
# production service and copy local provider credentials. This research candidate
# is synthetic-only. A reviewed, explicitly authorized private staging deployment
# must use separate infrastructure and the documented migration/recovery gates.
throw "Deployment shortcut disabled. See docs/VERCEL_DEPLOY.md and docs/contact-permissions.md."
