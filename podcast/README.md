# podcast

Post-production for a conversation that one recorder captured: two or more persons, one audio
file, no video. `bin/pod` makes a mastered episode, captions, a transcript for a blog, and
YouTube chapters from the raw recording.

| Path | What it is |
| --- | --- |
| `bin/pod` | The steps of the procedure as subcommands. It is a uv script, so it installs its own dependencies. |
| `bin/pod-align` | Forced alignment of each word to the audio (torchaudio MMS_FA, the method of WhisperX). |

## Requirements

- `uv` and `ffmpeg`
- whisper.cpp (`whisper-cli`) and a ggml large-v3 model
- The DeepFilterNet3 binary (`deep-filter` 0.5.6, from the DeepFilterNet GitHub releases)
- pyannote diarization through `twocam/bin/twocam-diarize`
- For `pod-align`: a Python with torch and torchaudio 2.11, the tested version (for example, the mist-vid venv)

## Procedure

Each step reads and writes plain files, so you can do a step again without the steps before
it. Times are seconds on the source recording. Only the files that `cut` writes use the edited timeline.

1. Change the recording to 16 kHz mono PCM and to 48 kHz float WAV.
2. Diarize the 16 kHz file with `twocam-diarize`. Record which label is which person.
3. Divide the voice audio into chunks of 28 s or less with `pod chunks`.
4. Transcribe each chunk with `whisper-cli -ojf`, then read the words with `pod words`.
5. Align the words with `pod-align`.
6. Find the voice audio that has no words with `pod holes --ref <second transcript>`.
7. Transcribe each hole clip, then merge the words with `pod fill`. Align again.
8. Give each word a speaker with `pod speakers`.
9. Read the `pod review` output. Write the corrections in a fixes file and apply it with `pod fix`. Align again.
10. Denoise with `deep-filter -D`. Limit the attenuation with the `--atten-lim-db` flag of deep-filter, or after the denoise with `pod mix --atten 24`. `pod mix` also checks that the two files line up.
11. Set one loudness for all speakers with `pod level`.
12. Write the content cuts in a remove file. Find the long pauses with `pod pauses`, then cut with `pod cut`.
13. Make the masters: `pod master --lufs -16` for the podcast file and `--lufs -14` for YouTube.
14. Transcribe the master again. Compare it with the edited words with `pod vote`, and add the second transcript as a voter.
15. Correct the drops that the vote finds with a second fix file, align, and cut again.
16. Write `chapters.json`. Then use `pod chapters`, `pod captions` and `pod transcript`.
17. Measure the source and the master with `pod qc`.

## Known problems

- whisper.cpp stops the DTW token times when flash attention is on, and flash attention is the
  default. Thus `pod-align` gives the word times.
- Whisper large-v3 skips words in long-form mode, and also at the start of a chunk. Chunks of
  28 s or less decrease the skips. `holes` and `vote` find the words that it skips.
- `holes` and `vote` must have a second recognizer. The transcript of the recorder app works. It has
  times for each utterance only, so `vote` puts its words at equal intervals in each utterance.
- Two Whisper passes with the same model make the same errors. A vote is stronger when the
  voters are different models.
- Do not operate two large models at the same time on a Mac with 8 GB of memory.

## Results on the first episode

The episode is 36 minutes from one recorder, with two speakers.

| Measure | Before | After |
| --- | --- | --- |
| Word centers on voice audio | 65.6% (Whisper times) | 91.9% (MMS_FA) |
| DNSMOS P.835 overall | 1.72 | 2.80 (the -16 LUFS master) |
| Loudness difference between the speakers | 3.05 LU | 0.08 LU |
| Integrated loudness, true peak | -24.0 LUFS, +2.1 dBTP | -16.0 LUFS, -1.8 dBTP |
