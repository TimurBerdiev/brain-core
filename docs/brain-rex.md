# Brain × Rex demo

Turn one Brain task into a Rex terminal block, answer its decision card on your phone, and see the result on the GitHub issue. This demo records a Yes or No; it does not start a coding agent, run commands from issues, or change anything outside the demo.

## Run it

On the machine running your Rex server, use a Brain workspace with Python 3, `gh` authenticated for the task repo, the [Rex CLI](https://www.superlogical.com/rex), and an existing Rex session. Use a disposable task owned by your workspace. From the workspace root:

```sh
scripts/task.sh new "Try the Rex decision demo"
WORKSPACE_ROOT="$PWD" python3 core/scripts/brain-rex.py 42 --session work
```

Replace `42` with the new issue number and `work` with your Rex session name or ID. In a standalone Brain Core checkout, use `scripts/brain-rex.py` instead of `core/scripts/brain-rex.py`. For a configured external task repo, use a ref such as `app#42`.

1. Brain claims the issue and starts a dedicated Rex block. The demo pane reports `blocked` with the question via Rex's Program Status Protocol. Brain reads that record and puts the issue in `input-needed` with a normal decision card.
2. In [Boss](../boss/README.md), or through an already configured Brain Slack or Telegram decision bridge, open the card and choose **Yes** or **No**. The client writes the answer to GitHub and moves the issue to `ready`. If your bridge writes comments as a separate GitHub account, pass `--answer-author <login>` for that trusted account.
3. Brain checks that the answer follows this run's card, quotes its question including the run suffix, and carries an explicit choice marker. Use an up-to-date client and choose an option rather than sending a note; older unmarked replies and note-only replies never send input to Rex. Brain sends only the chosen option and waits for a `done` status before logging the outcome on the issue and releasing the claim. It does not close the issue.

Keep the script running while you answer (default 10 minutes; change with `--timeout <seconds>`). The demo holds its claim during the wait so another worker won't take the issue when the answer moves it to `ready`. On timeout or interruption it releases the claim without changing the current issue status. Before retrying, close the old demo block, move the issue to `ready` if needed, and rerun. The demo does not resume a previous run or consume answers to old cards.

## Rex contract and offline verification

The `Rex` class in [brain-rex.py](../scripts/brain-rex.py) is the boundary. It uses [Rex CLI commands](https://www.superlogical.com/rex/docs/reference/cli) `rex run --json` (target from `block_ids[0]`), `rex block call … program_status`, and `rex send --submit`, scoped to the supplied session. The demo pane emits [OSC 7501](https://www.superlogical.com/rex/docs/build/program-status). The status adapter expects a JSON `records` list with decoded `msg` text, as shown in a [live CLI example](https://chetanconikee.com/posts/rex-one-primitive-at-a-time/). It polls the specific block rather than guessing from screen output or reading other panes.

The offline test simulates the Rex CLI responses and GitHub, runs the real demo pane program, and checks both options from card to GitHub log. A live Rex server and mobile clients are not exercised by that test:

```sh
python3 -m unittest discover -s scripts -p 'test_brain_rex.py'
```
