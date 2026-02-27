#!/bin/bash
export AI_PIPE_TOKEN=
export GITHUB_KEY=
export GITHUB_USER=
GITHUB_EMAIL=
export SECRET=n3hxG2jxdOnBSz8NHjuXDD9g_53FE-ZRiiAHu_ykqs_kJjO2GLl6PkLS-Lzmxvy7dV5mvpWwOXQcTs4Dt2_41vZP0BXgWR6Pg14OSoR2o74nEzLosfnZJXJMqvEtmgi2gywnKQTe688sIsrByxtFdbrEdl21AQkJYUk6SooL9lc
git config --global user.name ${GITHUB_USER}
git config --global user.email ${GITHUB_EMAIL}
uv run main.py --reload