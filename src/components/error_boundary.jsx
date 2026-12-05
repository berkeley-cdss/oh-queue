import React from "react";
import { useLocation } from "react-router-dom";

// What a page shows if it throws while rendering, instead of the whole app going
// blank. A new boundary for each path, so going to another page tries again.
export function PageErrorBoundary({ children }) {
  const { pathname } = useLocation();
  return <ErrorBoundary key={pathname}>{children}</ErrorBoundary>;
}

class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { failed: false };
  }

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (!this.state.failed) {
      return this.props.children;
    }
    // Plain, without the navbar or the app's state, since either may be what
    // failed; the link reloads the app from the server.
    return (
      <main className="container mt-5">
        <div className="alert alert-danger" role="alert">
          <p className="mb-0">
            Something went wrong on this page. Try reloading it.
          </p>
        </div>
        <a className="btn btn-primary" href={`${window.basePath}/`}>
          Home
        </a>
      </main>
    );
  }
}
