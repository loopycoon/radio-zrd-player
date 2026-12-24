# P0-C exclusive lab, mixed-rate inputs. One encoder for the mount.
settings.frame.audio.samplerate.set(48000)
tones = playlist(mode="normal", "/tones/synthetic.m3u")
output.icecast(
  %mp3(bitrate=320, samplerate=48000, stereo=true),
  fallible=true, host="check", port=8000, mount="/synthetic.mp3",
  password=file.contents("/tones/password"), public=false, tones
)
