"""Screens of the patient app, one module per step of the flow.

    language  -> camera -> reference -> tasks -> focus -> result
    (step 1)    (2)       (3)          (4)      (5)      (6)

Convention
----------
* A screen is a plain function ``show_...(app, ...)`` that receives the
  ``NayanApp`` (app/main.py) and builds the screen with its helpers:
  ``app.new_screen(name, step, title, body, say)``, ``app.actions(...)``,
  ``app.live_view(...)``, ``app.button(...)``, ``app.label(...)``,
  ``app.photo(...)``, ``app.run_job(...)``, ``app.later(...)``, ``app.t(...)``.
* Screens move on by calling the app's navigation methods
  (``app.show_tasks()``, ``app.show_focus("far")``, ...), never each other's
  module functions directly. ``NayanApp`` forwards those methods here, which
  keeps every screen module independent and editable in parallel.
* Flow state (session, tasks, trials, result) lives on the app object.
* ``app.screen_name`` values are a public contract used by tests and tools;
  change them only together with tests/test_app.py and tools/ui_snapshots.py.
"""
