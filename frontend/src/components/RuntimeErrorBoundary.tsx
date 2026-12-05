import { Component, type ReactNode } from "react";

interface Props { children: ReactNode }
interface State { hasError: boolean }

export class RuntimeErrorBoundary extends Component<Props, State> {
  state: State = { hasError: false };

  static getDerivedStateFromError(): State {
    return { hasError: true };
  }

  render() {
    if (this.state.hasError) {
      return <main className="runtime-error" role="alert"><span className="eyebrow">NOVAMIND AI</span><h1>The studio could not start.</h1><p>Reload the page to try again. If the problem continues, check the application configuration.</p><button className="primary-button" onClick={() => window.location.reload()}>Reload studio</button></main>;
    }
    return this.props.children;
  }
}
