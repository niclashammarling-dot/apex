"""CHECK 18's positive control (R184 a, 2026-12-09): an audit module that nothing references, kept in a fixture tree
CHECK 18 never scans on the real repo, so it cannot gain a reader by accident. Do not import or name it by path."""
VALUE = 1
