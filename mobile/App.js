import React, {useEffect, useRef, useState} from 'react';
import {ActivityIndicator, Alert, KeyboardAvoidingView, Modal, Platform, Pressable,
  RefreshControl, ScrollView, StyleSheet, Switch, Text, TextInput, View} from 'react-native';
import {SafeAreaProvider, SafeAreaView} from 'react-native-safe-area-context';
import * as SecureStore from 'expo-secure-store';
const {normalizeConnection, request, validateSnapshot} = require('./api');

const stamp = value => value ? new Date(value).toLocaleString() : 'Not started';
function Button({title, onPress, secondary=false, disabled=false}) {
  return <Pressable accessibilityRole="button" disabled={disabled} onPress={onPress}
    style={[styles.button,secondary && styles.secondary,disabled && {opacity:.5}]}>
    <Text style={[styles.buttonText,secondary && {color:'#24513e'}]}>{title}</Text></Pressable>;
}
function Field({label,value,onChangeText,...props}) {
  return <View style={{marginBottom:15}}><Text style={styles.label}>{label}</Text>
    <TextInput value={value} onChangeText={onChangeText} style={[styles.input, props.multiline && {minHeight:80}]} {...props}/></View>;
}
function Card({children}) { return <View style={styles.card}>{children}</View>; }

export default function App() {
  const [connection,setConnection] = useState(null);
  const [url,setURL] = useState('');
  const [key,setKey] = useState('');
  const [localHTTP,setLocalHTTP] = useState(false);
  const [remember,setRemember] = useState(false);
  const [snapshot,setSnapshot] = useState(null);
  const [tab,setTab] = useState('Overview');
  const [error,setError] = useState('');
  const [busy,setBusy] = useState(false);
  const [editor,setEditor] = useState(null);
  const [form,setForm] = useState({});
  const [sessionID,setSessionID] = useState(null);
  const [profile,setProfile] = useState(null);
  const lock = useRef(false);
  const revision = useRef(0);
  const set = (name,value) => setForm(current => ({...current,[name]:value}));
  useEffect(() => {
    let active = true;
    SecureStore.getItemAsync('edulink.connection').then(saved => {
      if (!active || !saved) return;
      const parsed = JSON.parse(saved);
      setURL(parsed.url || ''); setKey(parsed.key || ''); setRemember(true);
      setLocalHTTP((parsed.url || '').startsWith('http:'));
    }).catch(() => { if(active) setError('Saved connection could not be read. Enter it again.'); });
    return () => {active=false;};
  },[]);
  async function perform(work) {
    if (lock.current) return;
    lock.current=true; setBusy(true); setError('');
    try { await work(); }
    catch(e) {setError(e.message || 'Connection failed. Check the laptop and Wi-Fi.');}
    finally {lock.current=false;setBusy(false);}
  }
  async function reload(c=connection) {
    const current=revision.current;
    const data=validateSnapshot(await request(c,'/api/state'));
    if(current===revision.current) setSnapshot(data);
    return data;
  }
  async function connect() {
    await perform(async () => {
      const c=normalizeConnection(url,key,localHTTP);
      const data=validateSnapshot(await request(c,'/api/state'));
      if (remember) await SecureStore.setItemAsync('edulink.connection',JSON.stringify(c));
      else await SecureStore.deleteItemAsync('edulink.connection');
      setConnection(c);setSnapshot(data);setKey('');
    });
  }
  async function disconnect() {
    await perform(async () => {
      await SecureStore.deleteItemAsync('edulink.connection');
      revision.current++;setConnection(null);setSnapshot(null);setProfile(null);setSessionID(null);
      setKey('');setRemember(false);setError('');
    });
  }
  function addStudent(student) {
    setForm(student ? {...student,face_consent:Boolean(student.face_consent)} :
      {full_name:'',device_id:'',enrollment_status:'active',face_consent:false});
    setEditor('student');
  }
  function newClass() {
    setForm({subject:'',topic:'',subtopics:'',objectives:'',duration_minutes:'40',difficulty:'moderate',material:''});
    setEditor('class');
  }
  async function save() {
    await perform(async () => {
      if(editor==='student') {
        const data={full_name:form.full_name,device_id:form.device_id || '',
          enrollment_status:form.enrollment_status,face_consent:form.face_consent};
        await request(connection,'/api/students'+(form.student_id?'/'+form.student_id:''),form.student_id?'PUT':'POST',data);
      } else {
        const result=await request(connection,'/api/sessions','POST',{...form,duration_minutes:Number(form.duration_minutes)});
        setSessionID(result.session_id);setTab('Classes');
      }
      setEditor(null);await reload();
    });
  }
  async function action(name) {
    await perform(async () => {await request(connection,`/api/sessions/${sessionID}/${name}`,'POST',{});await reload();});
  }
  async function attendance(student,status) {
    await perform(async () => {await request(connection,`/api/sessions/${sessionID}/attendance`,'POST',
      {student_id:student.student_id,status});await reload();});
  }
  async function viewProfile(student) {
    await perform(async () => {setProfile(await request(connection,'/api/students/'+student.student_id));});
  }
  const students=snapshot?.students || [];
  const sessions=snapshot?.sessions || [];
  const selected=sessions.find(s=>s.session_id===sessionID);
  const live=sessions.find(s=>['active','paused'].includes(s.status));
  const readiness=()=>(snapshot?.readiness || []).map((r,i)=><View key={i} style={styles.divider}>
    <Text style={styles.subtitle}>{r.name} · {r.status}</Text><Text style={styles.body}>{r.detail}</Text></View>);
  return <SafeAreaProvider><SafeAreaView style={styles.safe}><KeyboardAvoidingView style={{flex:1}} behavior={Platform.OS==='ios'?'padding':undefined}>
    <View style={styles.header}><Text style={styles.brand}>EDULINK</Text><Text style={styles.kicker}>CLASSROOM COMPANION</Text></View>
    {error ? <View accessibilityRole="alert" style={styles.error}><Text>{error}</Text></View> : null}
    {busy && <ActivityIndicator color="#24513e"/>}
    {!connection ? <ScrollView contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
      <Text style={styles.title}>Your classroom,<Text>{'\n'}</Text>in your hand.</Text>
      <Text style={styles.body}>Connect to EduLink running on your Windows laptop. Your students and sessions stay on the laptop.</Text>
      <Card><Field label="Laptop server address" value={url} onChangeText={setURL} autoCapitalize="none" keyboardType="url" placeholder="https://your-laptop:8091"/>
        <Field label="Phone access key" value={key} onChangeText={setKey} autoCapitalize="none" autoCorrect={false} secureTextEntry placeholder="From data/phone_access.key"/>
        <View style={styles.switch}><Text style={styles.flex}>Remember connection in iPhone Keychain</Text><Switch value={remember} onValueChange={setRemember}/></View>
        <View style={styles.switch}><Text style={styles.flex}>Allow unencrypted trusted-Wi-Fi prototype</Text><Switch value={localHTTP} onValueChange={setLocalHTTP}/></View>
        {localHTTP && <Text style={styles.note}>HTTP exposes the access key and records to network interception. Use HTTPS for sensitive records. Never use public Wi-Fi or internet forwarding.</Text>}
        <Button title="Connect to classroom" disabled={busy} onPress={connect}/></Card>
      <Text style={styles.note}>This is a teacher-control app. AI teaching and robot integration follow the same development phases as Windows.</Text>
    </ScrollView> : <>
      <ScrollView horizontal style={styles.tabs} showsHorizontalScrollIndicator={false} contentContainerStyle={{gap:8,paddingHorizontal:18}}>
        {['Overview','Students','Classes','Schedule','Status'].map(t=><Pressable key={t} accessibilityRole="tab" accessibilityState={{selected:tab===t}}
          onPress={()=>setTab(t)} style={[styles.tab,tab===t&&styles.tabActive]}><Text style={{color:tab===t?'#fff':'#24513e'}}>{t}</Text></Pressable>)}
      </ScrollView>
      <ScrollView contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled"
        refreshControl={<RefreshControl refreshing={busy} onRefresh={()=>perform(()=>reload())}/> }>
        {tab==='Overview' && <><Text style={styles.title}>Every student.<Text>{'\n'}</Text>A chance to take part.</Text>
          <Card><Text style={styles.kicker}>CONNECTED TO YOUR LAPTOP</Text><Text style={styles.subtitle}>{students.filter(s=>s.enrollment_status==='active').length} enrolled students</Text>
          <Text style={styles.body}>{sessions.length} saved sessions · Teaching: {snapshot.teaching_state}</Text><Button title="START NEW CLASS" onPress={newClass} disabled={busy}/></Card>
          <Card><Text style={styles.subtitle}>{live?live.topic:'No active class'}</Text><Text style={styles.body}>{live?live.status:'Choose a topic and prepare your next session.'}</Text>
          {live&&<Button title="Open class" secondary onPress={()=>{setSessionID(live.session_id);setTab('Classes');}}/>}</Card>
          <Text style={styles.note}>BEGIN CLASS currently starts the session record. Automated teaching and verified live monitoring are not connected yet.</Text></>}
        {tab==='Students' && <><Text style={styles.title}>Students</Text><Button title="Add student" onPress={()=>addStudent()} disabled={busy}/>
          {students.map(s=><Card key={s.student_id}><Text style={styles.subtitle}>{s.full_name}</Text><Text style={styles.body}>{s.enrollment_status} · {s.category}</Text><Text style={styles.note}>Device: {s.device_id||'Not assigned'} · Face consent: {s.face_consent?'Recorded':'Not granted'}</Text>
          <Button title="View learning record" secondary onPress={()=>viewProfile(s)} disabled={busy}/><Button title="Edit profile" secondary onPress={()=>addStudent(s)} disabled={busy}/></Card>)}
          {!students.length&&<Text style={styles.body}>No students registered.</Text>}</>}
        {tab==='Classes' && <><Text style={styles.title}>Class sessions</Text><Button title="New class" onPress={newClass} disabled={busy}/>
          {selected ? <><Card><Button title="← All sessions" secondary onPress={()=>setSessionID(null)}/><Text style={styles.title}>{selected.topic}</Text><Text style={styles.body}>{selected.subject} · {selected.duration_minutes} minutes · {selected.status}</Text>
            <Text style={styles.body}>{selected.objectives}</Text>{selected.outline?<Text style={styles.body}>Suggested template:{'\n'}{selected.outline}</Text>:null}
            {selected.status==='draft'&&<Button title="Prepare class" disabled={busy} onPress={()=>action('prepare')}/>}
            {selected.status==='prepared'&&<Button title="BEGIN CLASS · session record" disabled={busy} onPress={()=>action('begin')}/>}
            {selected.status==='active'&&<Button title="Pause class" disabled={busy} onPress={()=>action('pause')}/>}
            {selected.status==='paused'&&<Button title="Resume class" disabled={busy} onPress={()=>action('resume')}/>}
            {selected.status!=='ended'&&<Button title="End class" secondary disabled={busy} onPress={()=>Alert.alert('End class?','This closes attendance for the session.',[{text:'Cancel',style:'cancel'},{text:'End class',onPress:()=>action('end')}])}/>}
            <Text style={styles.note}>Session tracking only; robot speech is not started here yet.</Text></Card>
            <Card><Text style={styles.subtitle}>Attendance</Text>{students.filter(s=>s.enrollment_status==='active').map(s=>{
              const a=snapshot.attendance.find(a=>a.session_id===sessionID&&a.student_id===s.student_id);
              return <View key={s.student_id} style={styles.divider}><Text style={styles.subtitle}>{s.full_name} · {a?.status||'Not checked in'}</Text>
              {selected.status!=='ended'&&<View>{['present','absent','excused'].map(v=><Button key={v} title={v} secondary disabled={busy} onPress={()=>attendance(s,v)}/>)}</View>}</View>;
            })}</Card><Card><Text style={styles.subtitle}>Readiness</Text>{readiness()}</Card></> : sessions.map(s=><Card key={s.session_id}>
              <Text style={styles.subtitle}>{s.topic}</Text><Text style={styles.body}>{s.subject} · {s.status}</Text><Text style={styles.note}>{stamp(s.created_at)}</Text><Button title="Open session" secondary onPress={()=>setSessionID(s.session_id)}/></Card>)}
          {!sessions.length&&!selected&&<Text style={styles.body}>No sessions saved yet.</Text>}</>}
        {tab==='Schedule'&&<><Text style={styles.title}>Weekly questions</Text><Text style={styles.body}>Saved prototype plan · {snapshot.week||'No plan yet'}</Text>
          {snapshot.plan.map((p,i)=><Card key={i}><Text style={styles.subtitle}>{p.student}</Text><Text style={styles.body}>{p.day} · {p.status} · Attempts: {p.attempts}</Text></Card>)}
          <Text style={styles.note}>Guaranteed opportunity tracking and adaptive practice are planned for Phase 5.</Text></>}
        {tab==='Status'&&<><Text style={styles.title}>Classroom status</Text><Card>{readiness()}</Card><Text style={styles.note}>Pull down to refresh records. Laptop must stay running on the same network. Device assignments are not proof of connection.</Text><Button title="Disconnect & forget access key" secondary onPress={disconnect} disabled={busy}/></>}
      </ScrollView>
    </>}
    <Modal visible={Boolean(editor)} animationType="slide" onRequestClose={()=>!busy&&setEditor(null)}>
      <SafeAreaView style={styles.safe}><ScrollView contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
        <Text style={styles.title}>{editor==='student'?'Student profile':'Prepare a class'}</Text>
        {editor==='student'?<><Field label="Full name" value={form.full_name} onChangeText={v=>set('full_name',v)} maxLength={100}/>
          <Field label="Device ID (optional)" value={form.device_id||''} onChangeText={v=>set('device_id',v)} autoCapitalize="none" maxLength={80}/>
          <View style={styles.switch}><Text style={styles.flex}>Active enrollment</Text><Switch value={form.enrollment_status==='active'} onValueChange={v=>set('enrollment_status',v?'active':'inactive')}/></View>
          <View style={styles.switch}><Text style={styles.flex}>Participant explicitly consents to face enrollment</Text><Switch value={Boolean(form.face_consent)} onValueChange={v=>set('face_consent',v)}/></View>
          <Text style={styles.note}>No face image is captured here. Consent is recorded but is not yet integrated with the legacy camera path.</Text></>:
          <><Field label="Subject" value={form.subject} onChangeText={v=>set('subject',v)} maxLength={100}/><Field label="Topic" value={form.topic} onChangeText={v=>set('topic',v)} maxLength={200}/>
          <Field label="Subtopics" value={form.subtopics} onChangeText={v=>set('subtopics',v)} multiline maxLength={2000}/>
          <Field label="Learning objectives" value={form.objectives} onChangeText={v=>set('objectives',v)} multiline maxLength={4000}/>
          <Field label="Duration (5–240 minutes)" value={form.duration_minutes} onChangeText={v=>set('duration_minutes',v)} keyboardType="number-pad"/>
          <Text style={styles.label}>Difficulty</Text>{['introductory','moderate','advanced'].map(d=><Button key={d} title={(form.difficulty===d?'✓ ':'')+d} secondary onPress={()=>set('difficulty',d)}/>)}
          <Field label="Lesson material (optional text)" value={form.material} onChangeText={v=>set('material',v)} multiline maxLength={50000}/></>}
        {error?<Text style={styles.note}>{error}</Text>:null}<Button title="Save" onPress={save} disabled={busy}/><Button title="Cancel" secondary disabled={busy} onPress={()=>setEditor(null)}/>
      </ScrollView></SafeAreaView>
    </Modal>
    <Modal visible={Boolean(profile)} animationType="slide" onRequestClose={()=>setProfile(null)}><SafeAreaView style={styles.safe}><ScrollView contentContainerStyle={styles.content}>
      <Text style={styles.title}>{profile?.full_name}</Text><Text style={styles.note}>{profile?.category} · {profile?.student_id}</Text>
      <Text style={styles.subtitle}>Answer history</Text>{profile?.answers.map(a=><Card key={a.id}><Text style={styles.subtitle}>{a.topic}</Text><Text style={styles.body}>{a.question}</Text><Text style={styles.body}>Answer: {a.answer||'No response'}</Text><Text style={styles.note}>{a.verdict} · {a.score==null?'Not scored':a.score}</Text></Card>)}
      <Text style={styles.subtitle}>Attendance history</Text>{profile?.attendance.map((a,i)=><Card key={i}><Text style={styles.body}>{a.topic} · {a.status}</Text><Text style={styles.note}>{stamp(a.checked_at)}</Text></Card>)}
      <Button title="Close record" secondary onPress={()=>setProfile(null)}/></ScrollView></SafeAreaView></Modal>
    </KeyboardAvoidingView></SafeAreaView></SafeAreaProvider>;
}

const styles=StyleSheet.create({
  safe:{flex:1,backgroundColor:'#f4f6f3'},content:{padding:22,paddingBottom:50},
  header:{paddingHorizontal:24,paddingVertical:18,backgroundColor:'#173d2e'},brand:{fontSize:23,fontWeight:'800',letterSpacing:3,color:'#e8f3dd'},
  kicker:{fontSize:10,letterSpacing:1.4,color:'#8ca68e',marginTop:5},title:{fontSize:30,fontWeight:'700',letterSpacing:-1,color:'#203c2b',marginBottom:20},
  subtitle:{fontSize:17,fontWeight:'600',color:'#254735',marginBottom:8},body:{fontSize:14,lineHeight:23,color:'#5c7164',marginBottom:12},
  note:{fontSize:12,lineHeight:20,color:'#6e796f',marginVertical:10},card:{padding:20,backgroundColor:'#fff',borderColor:'#dce4da',borderWidth:1,borderRadius:15,marginBottom:18},
  button:{backgroundColor:'#24583e',paddingVertical:14,paddingHorizontal:17,borderRadius:9,marginVertical:5},buttonText:{color:'#fff',fontWeight:'600',fontSize:14},
  secondary:{backgroundColor:'#e8eee4'},label:{fontSize:12,fontWeight:'600',color:'#516751',marginBottom:7},
  input:{borderWidth:1,borderColor:'#cfdacd',padding:13,borderRadius:8,fontSize:15,color:'#223c2c',backgroundColor:'#fff'},
  switch:{flexDirection:'row',alignItems:'center',gap:12,marginVertical:12},flex:{flex:1,color:'#425c49',fontSize:13,lineHeight:20},
  error:{backgroundColor:'#fff0cd',padding:14},tabs:{flexGrow:0,maxHeight:55,paddingVertical:8},tab:{paddingHorizontal:15,paddingVertical:10,borderRadius:20,backgroundColor:'#e4ebdf'},tabActive:{backgroundColor:'#24583e'},
  divider:{paddingVertical:13,borderBottomWidth:1,borderBottomColor:'#edf0e9'},
});
