# A single fallible source. The scheduler prepares the next verified file off the clock.
settings.frame.audio.samplerate.set(48000)
settings.log.level.set(2)

def take_next() =
  try
    response = http.get(
      headers=[("X-Air-Key", file.contents("/air/key"))],
      redirect=false, timeout=1.5, "http://scheduler:8091/next"
    )
    if response.status_code == 200 then
      request.create(response)
    else
      null
    end
  catch _ do
    null
  end
end

queue = request.dynamic(synchronous=true, retry_delay=1.0, take_next)
output.icecast(
  %mp3(bitrate=320, samplerate=48000, stereo=true),
  fallible=true, host="icecast", port=8000, mount="/main.mp3",
  name="RADIO ZRD", public=false, register_telnet=false,
  icy_metadata=["song", "title"], icy_song=fun (m) -> m["title"],
  send_icy_metadata=true, send_last_metadata_on_connect=true,
  password=file.contents("/auth/source"), queue
)
