import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';

test('worker answers capability requests only from the app origin',()=>{
  const listeners = new Map();
  const origin = 'https://app.example.test';
  const self = {location: {origin}, addEventListener: (name, handler) => listeners.set(name, handler)};
  runInNewContext(readFileSync(new URL('../backend/webassets/app/sw.js', import.meta.url),'utf8'), {self});
  const responses = [];
  const event = {data: {type: 'uladim-notifications-capabilities'},
    ports: [{postMessage: response => responses.push(response)}]};
  const receive = listeners.get('message');
  for(const blockedOrigin of ['', 'null', 'https://elsewhere.example.test']){
    receive({...event, origin: blockedOrigin});
  }
  assert.equal(responses.length, 0);
  receive({...event, origin});
  assert.equal(responses.length, 1);
  assert.equal(responses[0].supported, true);
  assert.equal(responses[0].version, 1);
});
