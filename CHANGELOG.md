# Changelog

One line per merged pull request, newest first: its purpose, in at most 15 words.

## Next

- Show only sanctioned ships on the map, and find the size filter more easily
- Map: compare satellite images of any place with our ships at that moment
- Count tanker loadings that were lost when a ship was silent at berth
- Map: show only the selected ship and its path, to follow one ship.
- A ship's journey shows straits it probably passed while we couldn't hear it
- Show on the strait replay the ships that passed while they were silent
- Stop using the deprecated aisstream feed and its false outage errors
- Floating storage counts only large oil tankers outside ports
- Daily charts count possibly dark and floating storage ships correctly, also for past days
- Removed price forecasts that never beat a simple guess; only proven big-move odds remain
- Ships on the UK sanctions list now show as sanctioned, beside the US list
- The site stays responsive while news is compared with past events
- Dashboard counts what ships do now, and calls a ship dark only with good reason
- News shows what oil really did after similar events, not an untested prediction
- Oil at sea is the same number on the Analytics page and the Dashboard
- Count about twice the oil per loading, and loadings that crews report days later
- Check our US crude exports against the official weekly figure of the EIA
- Compare the oil flow estimate with a method that no longer reads too low
- Show on a Data Quality tab which tankers have known capacity and cargo
- Show estimated cargo weight for more tankers, using ships of the same size
- Measure how many tankers per size have type, cargo weight and status
- See at a glance which way a ship travelled along its path
- Replay on the map how ships were counted at a strait
- Show how long ships really wait, and at the port that they name
- Ask IMF PortWatch for data only when it has something new, in few requests
- The ship's draft and speed chart loads again, without impossible drafts
- Average fleet speed counts only sailing tankers, without barges, also for past days
- "Coming" shows "No data" instead of 0 at ports where we hear no ships
- Remove oil prices stored on Sundays, when the market is closed, and stop new ones
- Charts per day start with a whole first day, not one that looks too low
- Take the ship feed's key out of the public code
- Hide the last river barges, by their call sign and up to 136 x 24 m
- Hide ships that a register knows are no tankers, such as cruise and container ships
- Explain why our strait counts are higher than those of PortWatch
- Hormuz shows its ships again, and straits we hardly hear show no zeros
- Leave river barges out of port cargo, the AI briefing, schedules and traffic lanes
- Ports where we hear no ships show "No data" instead of 0
- Ports page: past days, port visits and waiting times without river barges
- Count tankers at 21 straits, only ships that really passed, and flag unusual ones
- Port graph starts at 4 December: earlier days counted ships in the old port areas
- Hide the largest river barges too, which our own weight estimate kept visible
- Read and repair IMO numbers that ships send with two extra zeros
- Ask for the admin key before a server job that changes data starts
- Show the ship shapes in the replay; an oil drop marks crude ships
- Port graph shows daily averages, and counts ships on their way to every port
- Hide river barges that were counted as sea-going tankers
- Weigh each loaded ship against its own empty and full draft
- Data checks: no alarms for hidden STS events or barges with a wrong status
- Reconnect a ship position source that stays connected but stops sending
- Repair drafts that were stored ten times too small, and stop new ones (#292)
- Rules for every pull request, and this changelog

## 2026-12-25

- Fill port cargo, dark ships and Brent on the oil flow chart (#293)
- Remove deadweights that belonged to another ship with the same name (#291)
- Treat an impossible speed (102.3 knots) as unknown (#290)
- Look for wrong data in the live database, automatically (#289)
- Count one STS event per meeting, and each draft change once (#288)

## 2026-12-24

- Draw each tanker on the map by type and size (#287)
- Keep the EIA weekly stocks answer instead of asking again (#286)
- Count a ship once after its MMSI changes (#285)
- Follow dark ships to their new MMSI (#284)
- Say "possibly sanctioned" when only the MMSI matches (#283)
- Use fewer database connections (#282)
- Follow sanctioned ships across MMSIs; stop flagging reused numbers (#281)
- Join a ship's old and new routes, and draw silences as estimates (#280)
- Show only deadweights that have a source (#279)
- Estimate each ship's cargo weight (#278)
- Show the departure in the STS distance graph after one ship goes silent (#277)
- Follow ships through name and MMSI changes; hide fishing boats (#276)
- Separate gas ships in STS types; a used-up quota is no error (#275)
- Give each STS event one precise type, with better evidence (#274)
- Show the unit and period of the values an alert compares (#273)
- Let users add their own alert rules (#272)
- Show both STS tankers on one timeline, from source to destination (#270)

## 2026-12-23

- Require the admin token to reprocess satellite scenes (#268)
- Never lose satellite passes to a quota block (#266)
- Reopen database connections every 30 minutes (#265)
- Find transfers between large tankers and estimate the oil moved (#264)
- Show what uses memory in the server report (#262)

## 2026-12-22

- Fill more ship positions from the Open Waters list (#261)
- Write each figure on its bar in the port graph (#260)
- Use two Open Waters connections for more positions (#259)
- Improve and score the big-move outlook for Brent (#258)
- Show the average port wait for the chosen day (#257)
- Stop losing AIS data when a database batch is large (#256)
- Use less memory on the production server (#255)
- Add a read-only server memory report (#253)
- Show on the map where we ask Open Waters for positions (#252)
- Ask Open Waters where its stations really hear tankers (#251)
- Ask Open Waters about ports too (#250)
- Show the port graph for ports in their first week (#249)
- Fix missing time in port on the port graph (#248)
- Show time in port as line thickness (#245)
- Filter ships by port, with a daily port graph (#244)
- Fix clicks on a ship's trail (#243)
- Add an outlook for big Brent moves, scored on its results (#242)
- Stop wasting satellite quota; show the honest image status (#224)

## 2026-12-21

- Fix a false drop in STS counts; forecast from finished days only (#241)
- Keep the interface to charts; remove Statements (#240)
- Skip incident triage quietly without AI credit (#239)
- Keep the port wait forecast input stable when coverage changes (#237)
- Measure port wait from arrival to first berth, once per call (#235)
- Do not count port volumes from before we tracked the port (#233)
- Add open AIS data from Finland and Norway (#232)

## 2026-12-20

- Tap a ship in the replay to focus on it (#230)
- Add single-ship focus to the replay (#228)
- Explain why a ship is out of AIS range, and project it better (#227)
- Stop calling different ships duplicates (#226)
- Estimate barrels moved per day (#225)
- Define dark ships better, and estimate global oil on water (#223)
- Fix the flickering Radar button (#222)
- Try worldwide AIS coverage for one hour (#221)

## 2026-12-18

- Keep the Measure button on small phone screens (#214)
- Show satellite images from the time of an STS transfer (#213)
- Cover the big oil terminals with AIS (#212)
- Map berths and anchorages of 45 big oil terminals (#211)
- Fix a migration that blocked the deploy (#210)
- Correct port barrel volumes and compare them with IMF data (#205)

## 2026-12-17

- Stop the sentiment model from crashing the server (#198)
- Fix duplicate, junk and wrongly attributed statements (#197)
- Show the most common ship paths (#196)
- Fix the scheduler running out of memory (#195)
- Keep a ship's size stable across data sources (#193)
- Add a Statements tab: who said what, and the mood (#192)
- Work out port berth capacity from history, not typed numbers (#190)

## 2026-12-16

- Fix the Coverage button on phones (#189)
- Improve Hormuz data: coverage confidence, arrival times and cargo (#188)
- Add port history, and mark the days we could not see (#187)
- Add a voyage chart for each ship (#186)
- Compare several ports in one trend chart (#185)
- Show the areas we monitor on the map (#184)

## 2026-12-15

- Allow HTTPS for the API (#183)
- Require the admin token to fill in news data (#182)
- Accept a withheld forecast in the live check (#181)
- Leave out inland barges, and count dark ships honestly (#180)
- Test forecasts against a simple guess (#179)

## 2026-12-14

- Give the ship duplicate check time after a deploy (#176)
- Add the Oil Flow Pulse and daily data explorer (#175)
- Update the 11-year leaderboard with the latest model results (#174)

## 2026-12-13

- Add new market signals to the oil forecast (#171)
- Teach the forecast when moves continue or reverse (#170)
- Use only strong news in the forecast, with better ranges (#169)
- Show a news direction only when similar past events agree (#168)
- Score forecasts on settled prices (#167)
- Reduce false incidents from IMO conflicts and AIS reconnects (#165)
- Correct the times and impact labels of news events (#164)

## 2026-12-12

- Stop duplicate ships from coming back (#160)

## 2026-12-11

- Show the live error and accuracy of the forecast (#157)
- Show server load, and deploy more safely (#156)
- Estimate deadweight by hull class, and refuse impossible drafts (#155)

## 2026-12-09

- Check migrations before a merge (#153)
- Fix a migration name that blocked the deploy (#152)
- Add missing UAE oil ports and berth numbers (#146)

## 2026-12-08

- Tell berthed ships from anchored ones, and explain each state (#143)
- Show the time at any point of a ship's trail (#142)
- Fix the phone Measure button; fail a deploy that cannot download (#141)
- Do not mistake port waiting areas for GPS spoofing (#140)
- Show ship names in STS details and alerts (#139)

## 2026-12-07

- Detect spoofing more strictly (#138)
- Show all times in UTC (#137)
- Remove the repeated city name in port details (#136)
- Detect GPS spoofing and show it on the map (#135)
- Ignore wrong ship widths when matching Hormuz ships (#134)
- Show worldwide port status, conclusion first (#133)
- Replay up to 7 days of ship movement (#132)
- Remove bad-MMSI data, and protect STS and trails from spoofing (#131)
- Fix ships that shared one IMO number (#130)
- Fix the coast mask in Hormuz radar images (#129)
- Remove rocks and noise from radar images (#128)
- Refuse STS events caused by GPS spoofing (#127)

## 2026-12-06

- Protect ship identity from noisy sizes and cloned IMO numbers (#126)
- Check that every ship is unique, and repair what is not (#125)
- Join ship records only when the names are exactly equal (#124)
- Join duplicate records; a ship cannot meet itself (#123)
- Highlight where two STS ships touch (#122)
- Remove false jumps and mixed tracks from trails (#121)
- Require STS ships to be really close; show clearer trails (#120)

## 2026-12-05

- Retry radar images when the source limits us (#119)
- Find ships in radar images more accurately (#118)
- Remove a weak price alert, and explain the scores (#117)
- Remove single false points caused by GPS jamming (#116)
- Make the live site check reliable (#115)
- Check the live site after every deploy (#114)

## 2026-12-04

- Fix interface, data and duplication bugs from an audit (#113)
- Stop merging separate news events (#112)
- Include dark ships in search (#111)
- Add radar images, matched to ships (#110)
- Remove false STS events in ports and with small ships (#109)
- Load satellite detections on the map (#108)
- Leave out harbour craft and small barges (#107)

## 2026-12-03

- Rebuild strait passages faster, and close stale ones (#106)
- Correct forecast prices, and hide low-confidence noise (#105)
- Show the full trail of a ship (#104)
- Recalculate past port figures with exact port areas (#103)
- Draw berth and anchorage areas on the map (#102)
- Use exact port areas, and leave out small barges (#100)

## 2026-12-02

- Score the live forecast, and show the real futures curve (#99)
- Fix a strait monitoring crash (#98)
- Keep working when hormuz.now is unavailable (#95)

## 2026-12-01

- Run the deep forecast models live (#96)
- Build the deep oil forecast model (#92)

## 2026-11-29

- Stop false delays from old arrival times (#91)
- Track ship schedules, delays and expected routes (#90)

## 2026-11-26

- Prevent database deadlocks between ship writers (#87)

## 2026-11-24

- Ignore short outages, and close quiet incidents (#85)
- Make the incident agent reliable and cheaper (#84)
- Open one issue per incident area (#82)
- Remove duplicate satellite passes (#79)

## 2026-11-23

- Break trails at impossible jumps (#75)
- Colour ships by what they are doing (#74)
- Add read-only debug tools (#73)
- Remove false long-distance spikes from trails (#72)
- Show more ships, and fix outdated dark status (#71)
- Fix a crash when cleaning up old positions (#70)
- Replace a dead news source, and respect limits (#69)
- Turn automatic incident handling back on (#68)
- Add live Hormuz positions and satellite ship detection (#59)

## 2026-11-22

- Cover six more coastal oil routes (#62)
- Refuse positions that jump impossibly far (#61)
- Detect Hormuz and Bosporus passages despite gaps (#60)
- Count strait passages after longer silences (#58)
- Make the incident agent cheaper (#57)
- Keep the market briefing working when one AI provider fails (#56)
- Extend strait lines, and allow recalculating (#55)
- Check every pull request before merge and deploy (#54)
- Fix a strait API crash (#53)
- Run incident handling by hand only (#52)
- Fill in past strait passages (#47)
- Stop asking dead news feeds (#46)
- Detect strait passages by crossing a line (#45)
- Handle limits of the GDELT news source (#44)
- Combine incident triage and fix in one run (#40)
- Fix an incident fix job that never ran (#39)

## 2026-11-21

- Watch warnings, and slow down when news sources limit us (#36)
- Add AI market briefings (#35)
- Fix the uptime check address (#34)
- Start the incident fix agent automatically (#33)

## 2026-11-20

- Link news events to later oil price moves (#32)
- Fix a strait monitoring crash (#31)
- Test the incident pipeline with a planned error (#29)
- Keep incident monitoring alive when other parts fail (#28)

## 2026-11-18

- Add strait traffic, diversions and delays to market data (#27)
- Fix STS data in ship states (#26)
- Fill in missing oil snapshots, and stop useless reconnects (#21)
- Fix a crash in the daily market data (#20)

## 2026-11-15

- Allow recalculating past market data (#16)
- Free server disk space on deploy (#15)
- Rank which signals move with the oil price (#14)
- Calculate daily market data as it was known that day (#13)
- Show full routes of STS ships (#12)
- Keep the newest points of a trail (#11)
- Require both STS ships to be seen within 15 minutes (#10)
- Show ship and STS details below the map (#9)
- Fix ship selection and STS details on phones (#8)
- Use Brent and WTI futures prices (#7)
- Load STS trails faster (#6)
- Fix the dark map background (#5)

## 2026-11-14

- Remove duplicate STS events, and highlight the ships (#4)

## 2026-11-13

- Fix loading of STS trails (#3)
- Remove ships that are not tankers, and save storage (#2)

## 2026-04-10

- Add global oil data and its database (#1)
