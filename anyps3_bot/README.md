# Level bot

A program that plays the first level of the original game (`great_clock_a`, BCES00511) through the virtual pad. It is an algorithm, not
a trained network. It only **reads** guest memory; the game is not patched and nothing is written to it.

No route, room, object position or timing of the level is in the code. In every cycle the bot

1. **looks** (`eyes.py`, `collision.py`): reads the collision geometry of the level and of the objects around the hero, and which of them move;
2. **maps** (`nav.c`): columns of 0.25 m with floors and solid cells, 80 × 80 m around the hero;
3. **plans**: Dijkstra over walking and jumping, towards the place with the most unvisited surroundings for its cost;
4. **moves** (`brain.py`): closed-loop walking (slower at edges), jumps with up to three boosts;
5. **fights**: a radar follows the bounding boxes of all bodies; what has the size of a living thing and moves is attacked when it comes near.
   The hero strikes, steps aside and stays on the floor;
6. **learns**: visited places, landings that failed, depths that kill, obstacles the map does not show, where a cyclic platform rests, and places
   where pushing opened a way.

Special means when the map shows nothing new: push along the end of a way (doors, triggers), watch moving machines for surfaces that
stay, wait for platforms that come and go, go to big machines that were seen to come back to the same place, look around with every shoulder button when the stick does not move the hero.

What is specific to this game, not to the level: the addresses of position, camera, health and the physics hub, and the measured reach of the jumps.
The bot stops with `RESULT level completed` when the game replaces the static world by another one.

## Use

Start a build with the virtual pad (`ANYPS3_VIRTUAL_PAD_CONTROL`), `ANYPS3_FRAME_TRIGGER=FILE`, a sufficient `ANYPS3_FRAME_LIMIT` and, for a silent
run, `SDL_AUDIODRIVER=dummy ANYPS3_AUDIO_SINK=null`. Load the level, then:

```bash
python -m anyps3_bot.brain RUN_DIRECTORY --trigger FILE --out NEW_DIRECTORY --seconds 3600
```

`--memory FILE` keeps deaths, deadly depths, places that opened a way and the order of buttons that freed the hero for later runs. In the
measurements so far it brought no gain, so it is off by default. Delete the file to start from nothing.

Exit code 0: level completed. The current version did it in 7 of 7 runs, with 0–3 deaths, in 13–23 minutes
([record](../docs/knowledge/experiments/2026-12-23-level-bot.md)).

Requires Linux, a C compiler and ImageMagick. `NEW_DIRECTORY` receives `log.txt` and a picture every ten seconds.
Tests: `python -m unittest tests.test_bot_nav`. Memory format: [COLLISION.md](COLLISION.md).
