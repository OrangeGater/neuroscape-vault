// Accounts and cross-device sync: Firebase Authentication (Google or email + password)
// and Cloud Firestore (one document per user: users/{uid}). index.html talks to this file through
// window.NSVCloud and the events "nsv-cloud", "nsv-user", "nsv-remote" and "nsv-cloud-error".
// Settings live in firebase-config.js; without them the site keeps working, saving to this browser only.
const V = "12.7.0";
const emit = (name, detail) => window.dispatchEvent(new CustomEvent(name, { detail }));
const cfg = window.NSV_FIREBASE;

if (!cfg || !cfg.apiKey || !cfg.projectId) {
  window.NSVCloud = { ready: false };
  emit("nsv-cloud", { ready: false });
} else {
  try {
    const [{ initializeApp }, A, F] = await Promise.all([
      import(`https://www.gstatic.com/firebasejs/${V}/firebase-app.js`),
      import(`https://www.gstatic.com/firebasejs/${V}/firebase-auth.js`),
      import(`https://www.gstatic.com/firebasejs/${V}/firebase-firestore.js`),
    ]);
    const app = initializeApp(cfg);
    const auth = A.getAuth(app), db = F.getFirestore(app);
    let user = null, unsub = null;

    const ERRORS = {
      "auth/invalid-credential": "That email and password don't match an account.",
      "auth/wrong-password": "That password isn't right.",
      "auth/user-not-found": "There's no account with that email. Press “Create account” to make one.",
      "auth/email-already-in-use": "There's already an account with that email. Press “Sign in” instead.",
      "auth/invalid-email": "That email address doesn't look right.",
      "auth/weak-password": "Use a password with at least 6 characters.",
      "auth/missing-password": "Type your password.",
      "auth/too-many-requests": "Too many tries. Wait a few minutes, then try again.",
      "auth/popup-closed-by-user": "The Google window was closed before signing in.",
      "auth/cancelled-popup-request": "The Google window was closed before signing in.",
      "auth/popup-blocked": "Your browser blocked the Google window. Allow pop-ups for this site and try again.",
      "auth/unauthorized-domain": "This web address isn't allowed to sign in yet (add it under Firebase → Authentication → Settings → Authorized domains).",
      "auth/operation-not-allowed": "This sign-in method is turned off in Firebase (Authentication → Sign-in method).",
      "auth/network-request-failed": "Couldn't reach the sign-in service. Check your connection.",
      "permission-denied": "The account database refused access. Check the Firestore security rules.",
    };

    window.NSVCloud = {
      ready: true,
      google: () => A.signInWithPopup(auth, new A.GoogleAuthProvider()),
      signIn: (email, pw) => A.signInWithEmailAndPassword(auth, email, pw),
      signUp: (email, pw) => A.createUserWithEmailAndPassword(auth, email, pw),
      reset: email => A.sendPasswordResetEmail(auth, email),
      signOut: () => A.signOut(auth),
      // state: a JSON string of { owned, deleted, history } (a string, because Firestore can't store nested arrays)
      save: state => user ? F.setDoc(F.doc(db, "users", user.uid), { state, v: 1, updated: F.serverTimestamp() }) : Promise.resolve(),
      errorText: e => ERRORS[e?.code] || `Something went wrong (${e?.code || e?.message || e}).`,
    };

    A.onAuthStateChanged(auth, u => {
      user = u;
      if (unsub) { unsub(); unsub = null; }
      emit("nsv-user", u ? { uid: u.uid, email: u.email || "", name: u.displayName || "" } : null);
      if (!u) return;
      unsub = F.onSnapshot(F.doc(db, "users", u.uid), snap => {
        if (snap.metadata.hasPendingWrites) return; // our own write, not yet confirmed
        const d = snap.exists() ? snap.data() : null;
        emit("nsv-remote", { exists: !!d, state: d?.state || null, updated: d?.updated?.toMillis?.() || null });
      }, err => emit("nsv-cloud-error", { message: window.NSVCloud.errorText(err) }));
    });
    emit("nsv-cloud", { ready: true });
  } catch (err) {
    console.error(err);
    window.NSVCloud = { ready: false, broken: true };
    emit("nsv-cloud", { ready: false, broken: true });
  }
}
