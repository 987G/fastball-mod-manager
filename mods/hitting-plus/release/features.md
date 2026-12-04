**A beta**
- **Still being tuned:** it plays well enough to try, but some numbers are still off from MLB's (see "What it gets wrong for now" below)
- **One switch:** switching Hitting++ on turns all of it on; the parts are made to work together
- **Every team:** it changes the game for you and the computer alike

**Hitters**
- **Real swing timing:** computer batters time their swings like real 2026 hitters, a little later against faster pitches, so they pull the ball and go the other way as often as real hitters do
- **Real contact:** computer batters swing and miss, and hit the ball as hard and at the same angles, about as often as real hitters do
- **Real speed to first:** batters run to first base at their real top speed (the game ran every batter about 1.5 ft/s slower on the way to first)

**Batted balls**
- **Real flight:** every batted ball, yours too, flies with real spin, air drag and gravity, so it carries as far and hangs as long as real ones; pitches and throws fly as before
- **Real air:** a ball carries farther in thin, warm or damp air, so Coors Field plays like Coors Field
- **Real weather:** the ball flies in each park's real temperature and wind for the month and time of day; domes and closed roofs keep the game's indoor air
- **Real bounces:** balls bounce and roll on grass, dirt and turf the way measured baseballs do
- **Slow rollers keep rolling:** a ball that is already rolling no longer stops short after a few small hops (new in 0.1.2)
- **Choppers:** balls topped into the dirt in front of the plate hop as high as real ones measured from MLB video, and leave the bat with topspin (new in 0.1.2)
- **Your PCI after a swing:** the pitch view draws the ball and your PCI in the same place, so a ball on your PCI looks on it (new in 0.1.2)

**Fielders**
- **Real positions:** outfielders stand as deep as real ones (about 22 feet deeper in left and right, 11 in center), and infielders start where real 2026 infielders do for the situation and the batter; the game still decides when to shift, play in or hold a runner
- **Fair catches:** fielders chasing a fly ball get the same reach as on any other ball, not twice as much, and turning around to chase a ball costs them the time it takes

**Umpires**
- **Real strike zone:** plate umpires call the zone like real 2026 umpires: a bit wider, tighter with two strikes, with rounder corners
- **ABS challenges:** a challenge is judged against the real 2026 ABS zone
- **The zone you see:** the pitch history and the outline over the catcher show the same zone ABS challenges use (new in 0.1.1)

**What it gets wrong for now**
- **Too many home runs:** computer hitters hit home runs more often than MLB hitters do (about 1 in 20 plate appearances, MLB about 1 in 33)
- **Too many ground-ball hits:** hard ground balls find holes too often, so more balls in play fall for hits than in MLB
- **Infielders' first step:** how far an infielder reaches and how fast he first moves are still the game's own
- **Fly balls after they land:** a fly ball that drops in the outfield stops a little sooner than a real one, and hops on grass are a bit low
- **Park walls:** each park keeps the game's own walls and distances
- **Scoreboard weather:** the scoreboard, the play-by-play and the game's weather settings still show the game's own weather, while the ball flies in the park's real weather (the scoreboard may say 52 F on a night the ball flies in 84 F)
- **Wind:** the ball feels the wind at 0.15 times the speed the game shows, because that is how much real wind moved real batted balls; a 15 mph wind blowing out carries a deep fly ball about 10 feet farther
- **A resumed game:** after you restart the game, a saved game flies in the game's own weather until the game picks the weather again

**With Arcade**
- **Ball gravity and Spin break:** these two Arcade switches change the same parts of the game as Hitting++, so they cannot be on together with it: the Mod Manager will not start the game while either one is on, and the game's F4 list leaves them out while Hitting++ is on
- **Ball air:** Arcade's Ball air dial does nothing while Hitting++ is on, since Hitting++ works out the air itself
