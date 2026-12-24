import {
  signIn as amplifySignIn,
  signOut as amplifySignOut,
  getCurrentUser as amplifyGetCurrentUser,
  fetchAuthSession,
} from 'aws-amplify/auth';

// Sign in
export const signIn = async (username: string, password: string) => {
  try {
    const { isSignedIn } = await amplifySignIn({ username, password });
    if (isSignedIn) {
      const user = await amplifyGetCurrentUser();
      return { success: true, user };
    }
    return { success: false, error: 'Sign in failed' };
  } catch (error) {
    console.error('Error signing in:', error);
    return { success: false, error };
  }
};

// Sign out
export const signOut = async () => {
  try {
    await amplifySignOut();
    return { success: true };
  } catch (error) {
    console.error('Error signing out:', error);
    return { success: false, error };
  }
};

// Get current authenticated user
export const getCurrentUser = async () => {
  try {
    const user = await amplifyGetCurrentUser();
    return { success: true, user };
  } catch (error) {
    console.error('Error getting current user:', error);
    return { success: false, error };
  }
};

// Get current session
export const getCurrentSession = async () => {
  try {
    const session = await fetchAuthSession();
    return { success: true, session };
  } catch (error) {
    console.error('Error getting current session:', error);
    return { success: false, error };
  }
};

// Get JWT token
export const getJwtToken = async () => {
  try {
    const session = await fetchAuthSession();
    return session.tokens?.idToken?.toString() || null;
  } catch (error) {
    console.error('Error getting JWT token:', error);
    return null;
  }
};

// Check if user is authenticated
export const isAuthenticated = async () => {
  try {
    await amplifyGetCurrentUser();
    return true;
  } catch (_error) {
    return false;
  }
};
