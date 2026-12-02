# Research Directions for Artist Recommendations After the Course Project

This proposal is for a separate study **after the course project is complete**. Imagine a music streaming platform as the client. Its editors have a limited number of playlist spots and want to recommend artists whose music genuinely interests listeners. Raw play counts can guide discovery, but purchased chart positions or artificial streams could influence which artists get noticed.

The course dashboard provides a starting point. It compares artists using observed listening activity. The proposed study would also need a release calendar, records of how much audio listeners actually played, and information about how creators use music in short videos. [Course project scope](README-phase3.md) · [Current cleaning method](new_clean_method.md)

## 1. Compare each artist’s release pace with that of similar artists

Count the distinct new recordings each artist releases in the same four-week period. Use the date each recording first became available on the platform. Compare an artist’s count with the median and upper end of the range for artists in a similar genre and audience-size group. Also compare it with the artist’s own usual pace.

Suppose an artist releases 20 tracks in a month when most peers release two. A 20-track album released on one day has a different explanation from 20 separate releases spread across the month. Editors should also check for reissues and uploads of older recordings. If the release burst coincides with a sharp rise in plays concentrated among a few accounts, the platform’s review team could investigate before editors rely on the ranking. Release volume alone cannot establish that anyone bought plays.

## 2. Measure how much of each song listeners hear

For each play, divide the number of distinct seconds of audio heard by the song’s full length. A listener who plays the first minute of a four-minute song and then skips heard **60 out of 240 seconds, or 25%**. Hearing that first minute twice still covers 25% of the song. The course data give track length where available. Measuring the share heard would require playback records that identify pauses, skips, and repeated sections.

One early skip tells us little about a song’s overall appeal. If many different listeners leave at the same point, that pattern gives editors something to investigate. Compare songs of similar length in the same setting, such as an editorial playlist or a listener’s own selection. Give each listener equal weight in the song summary, report how many people it covers, and check whether listeners later save or revisit the track.

## 3. Use track length to guide where a song might fit

Start with trial groups such as under one minute, one to under two minutes, two to under five minutes, and five minutes or longer. Compare listening patterns within each group. For short-video recommendations, record both the full song length and the length of the excerpt creators select. A 15-second chorus from a four-minute song could work well as background music even when the full recording also suits a playlist.

To test that fit, count how many different creators use the excerpt in published videos and how often they choose it after previewing it. For playlists, look at sustained listening, saves, and return visits. An artist can show promise in both settings.

## A first pilot for the platform

Compare the course project’s shortlisting approach with one informed by these three measures over a later release period. Give artists from both lists comparable playlist placement and time on display. Track how often people who discover an artist save a song or come back. For each recommendation, show editors which tracks drew interest, how many listeners contributed, and where the music might fit. Also record how often reviewers clear unusual release activity as legitimate. That last measure would help the platform spot a rule that repeatedly flags ordinary album releases.
