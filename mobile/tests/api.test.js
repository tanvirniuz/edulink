const test = require('node:test');
const assert = require('node:assert/strict');
const {normalizeConnection,request,validateSnapshot}=require('../api');
const key='x'.repeat(40);
test('HTTPS and explicit private-network prototypes only',()=>{
  assert.equal(normalizeConnection('https://classroom.example',key).url,'https://classroom.example');
  assert.throws(()=>normalizeConnection('http://192.168.1.2:8091',key));
  assert.equal(normalizeConnection('http://192.168.1.2:8091',key,true).url,'http://192.168.1.2:8091');
  for(const url of ['http://example.com','http://192.168.evil.example','https://name:pass@example.com','https://example.com/path','https://example.com/?token=x'])
    assert.throws(()=>normalizeConnection(url,key,true));
  assert.throws(()=>normalizeConnection('https://example.com','short'));
});
test('credential is in header, not URL; errors propagate',async()=>{
  let sent;
  const c={url:'https://classroom.example',key};
  const result=await request(c,'/api/sessions','POST',{topic:'Plants'},async(url,options)=>{
    sent={url,options};return {ok:true,json:async()=>({session_id:'one'})};
  });
  assert.equal(result.session_id,'one');assert.equal(sent.options.headers.Authorization,'Bearer '+key);
  assert.equal(sent.url,'https://classroom.example/api/sessions');assert.equal(sent.options.redirect,'error');
  await assert.rejects(()=>request(c,'/api/state','GET',undefined,async()=>({ok:false,json:async()=>({error:'Invalid key'})})),/Invalid key/);
});
test('wrong servers are rejected before the UI consumes records',()=>{
  assert.throws(()=>validateSnapshot({status:'ok'}),/compatible EduLink/);
  assert.throws(()=>validateSnapshot(null),/compatible EduLink/);
  const data={students:[],sessions:[],attendance:[],plan:[],readiness:[],teaching_state:'IDLE'};
  assert.equal(validateSnapshot(data),data);
});
