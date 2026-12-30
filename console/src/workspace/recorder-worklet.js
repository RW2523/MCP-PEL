// The microphone's samples, one channel, handed to the page as they arrive (A1, ADR-0050). Its own
// file because the page's security policy allows scripts from this server only, never inline.
class Recorder extends AudioWorkletProcessor {
  process(inputs) {
    const channel = inputs[0]?.[0];
    if (channel) this.port.postMessage(channel.slice(0));
    return true;
  }
}
registerProcessor("pel-recorder", Recorder);
