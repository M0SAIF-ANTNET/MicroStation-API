# MDL / COM option (not implemented)

The VBA module is enough for 2D line work and needs no SDK. If the project later needs elements VBA
does not expose well (complex chains, custom element types, faster large drawings), the alternative
is a native bridge:

* **MDL (C++)**: a `.ma` application loaded in V8i, driven by a small command file, or
* **COM**: V8i's COM automation, driven from Python on Windows.

Both would implement the same contract as the VBA module: read a plan, draw, save, write receipts.
The Python adapter already separates plan writing, launching and receipt checking, so only the
launch step changes. This folder is a placeholder for that work; nothing here is implemented or
tested.
