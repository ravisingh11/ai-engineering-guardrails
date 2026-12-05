# Get the first real result

This walkthrough uses the v2.4.0 candidate source. Published v2.3.4 does not
include the new launcher or adoption command. Use a clean feature branch in
your application repository and Git, a POSIX shell, and Python 3.11+.

1. From the toolkit source, inspect and preview your application installation:

   ```sh
   tooling/ai-toolkit discover --target /path/to/application
   tooling/ai-toolkit init --target /path/to/application --components proof --no-actions --preview
   ```

2. Apply the reviewed installation:

   ```sh
   tooling/ai-toolkit init --target /path/to/application --components proof --no-actions --yes
   ```

3. In the application, configure `.proof/commands.json` with its real test
   command. For a repository that uses unittest, an example is:

   ```json
   {"version": 1, "commands": {"unit-tests": "python3 -m unittest discover"}}
   ```

   This file belongs to the application. Keep credentials out of it. Nonempty
   environment variables override file commands consistently in local checks
   and CI. Install the application's dependencies separately before testing.

4. Review and commit the installation and application-owned configuration on
   your feature branch. Then inspect setup from the toolkit source:

   ```sh
   tooling/ai-toolkit doctor --target /path/to/application
   ```

   Missing optional prerequisites remain visible. Doctor executes no producers.

5. When ready to run the selected checks:

   ```sh
   tooling/ai-toolkit check --target /path/to/application --base-ref origin/main
   ```

   This runs supported selected producers, including the configured tests, and
   records results for the exact clean HEAD. Inspect Unit Tests and the other
   rows separately. Unconfigured providers remain unverified. Advisory `ALLOW`
   does not mean every check passed or that merging is authorized.

The launcher selects a supported installed interpreter without installing or
changing anything. If none is available, it exits with a clear version message.
Use the [full walkthrough](quickstart.md) when adopting skills, hosted workflows,
external providers, or enforcement. For collectors, use the [adoption export](adoption.md).
