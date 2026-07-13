# The box a terminal under test runs in, unless a project brings its own.
#
# An image to run a tuti suite in, if you want your tests isolated. tuti does not
# require this — it drives a tmux pane wherever the test already runs — but a
# container is the honest place to put isolation: around the whole test run, not
# around each terminal.
#
# tmux is the only thing tuti needs. The rest is what a TUI needs to render at all.
FROM debian:bookworm-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
      tmux \
      ncurses-base \
      ncurses-term \
      ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# A terminal whose size and colours are decided by the test, not by whatever
# host the test happens to run on. This is what makes a clip reproducible.
# (tuti's own tmux server never reads a .tmux.conf, so there is none to ship.)
ENV TERM=xterm-256color
ENV LANG=C.UTF-8
ENV LC_ALL=C.UTF-8

WORKDIR /work
