// Leaving the application for another address, e.g. the sign-out page of the identity provider.
export function leaveTo(url: string): void {
  window.location.assign(url);
}
