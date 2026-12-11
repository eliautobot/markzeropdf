class ReviewRecorder extends AudioWorkletProcessor {
  process(inputs) {
    const buffer=inputs[0]?.[0];
    if(buffer?.length){
      const chunk=buffer.slice();
      this.port.postMessage(chunk,[chunk.buffer]);
    }
    return true;
  }
}
registerProcessor('review-recorder',ReviewRecorder);

