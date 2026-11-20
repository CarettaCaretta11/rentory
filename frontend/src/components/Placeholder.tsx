/** Temporary page body until the owner builds the real screen. Delete once unused. */
export default function Placeholder(props: { title: string; owner: string; brief: string }) {
  return (
    <div>
      <h1>{props.title}</h1>
      <p className="muted">
        Owner: {props.owner}. Spec: <code>{props.brief}</code>
      </p>
    </div>
  )
}
