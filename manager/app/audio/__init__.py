"""The game's sound file formats, on their own (no manager imports), so any tool can use them:

xvag.py    XVAG streams and clips: read the header, write a new file around new audio keeping the other chunks
skx.py     .SKX archives with their .TBL records and .KEY names and spoken lines; .BNK bank names
wav.py     RIFF WAVE in (PCM 8/16/24/32-bit, float) and out (16-bit PCM); .AT9 headers
sadpcm.py  the SADPCM codec (needs numpy; the sound worker imports it)

All standard library except sadpcm.py. Errors are one plain sentence (XvagError, SkxError, WavError).
"""
