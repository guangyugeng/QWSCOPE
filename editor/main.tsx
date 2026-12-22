import {createRoot} from 'react-dom/client'
import {useState} from 'react'
import ArtifactEditor from './ArtifactEditor'
const field=parent.document.querySelector<HTMLTextAreaElement>('#code')!
function App(){
 const [value,set]=useState(field.value)
 return <ArtifactEditor path={field.dataset.path!} value={value} readOnly={false} onChange={s=>{field.value=s;set(s);field.dispatchEvent(new Event('input'))}}/>
}
createRoot(document.getElementById('root')!).render(<App/>)
