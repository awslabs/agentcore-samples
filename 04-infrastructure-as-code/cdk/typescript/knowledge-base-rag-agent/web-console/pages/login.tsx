import React, { useState, useEffect } from 'react';
import { useRouter } from 'next/router';
import {
  Box,
  Button,
  Card,
  CardContent,
  Container,
  TextField,
  Typography,
  Alert,
  CircularProgress,
  Paper,
} from '@mui/material';
import { useForm, Controller } from 'react-hook-form';
import { useAuth } from '../contexts/AuthContext';

interface LoginFormInputs {
  username: string;
  password: string;
  newPassword: string;
}

const Login: React.FC = () => {
  const router = useRouter();
  const { isAuthenticated, isLoading, signIn, completeNewPassword, error: authError } = useAuth();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Cognito asked for a new password (first sign-in with a temporary one)
  const [newPasswordRequired, setNewPasswordRequired] = useState(false);

  const {
    control,
    handleSubmit,
    formState: { errors },
  } = useForm<LoginFormInputs>({
    defaultValues: {
      username: '',
      password: '',
      newPassword: '',
    },
  });

  // Redirect to dashboard if already authenticated
  useEffect(() => {
    if (isAuthenticated) {
      router.push('/dashboard');
    }
  }, [isAuthenticated, router]);

  const onSubmit = async (data: LoginFormInputs) => {
    setLoading(true);
    setError(null);

    try {
      if (newPasswordRequired) {
        const done = await completeNewPassword(data.newPassword);
        if (done.success) {
          router.push('/dashboard');
        } else {
          setError('Could not set the new password. Check it meets the password policy.');
        }
        return;
      }
      const result = await signIn(data.username, data.password);

      if (result.success) {
        router.push('/dashboard');
      } else if (result.newPasswordRequired) {
        setNewPasswordRequired(true);
      } else {
        setError('Invalid username or password');
      }
    } catch (err) {
      setError('An error occurred during sign in');
      console.error('Sign in error:', err);
    } finally {
      setLoading(false);
    }
  };

  if (isLoading) {
    return (
      <Container maxWidth="sm">
        <Box
          sx={{
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            minHeight: '100vh',
          }}
        >
          <CircularProgress />
          <Typography variant="body1" sx={{ mt: 2 }}>
            Checking authentication status...
          </Typography>
        </Box>
      </Container>
    );
  }

  return (
    <Container maxWidth="sm">
      <Box
        sx={{
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
          minHeight: '100vh',
        }}
      >
        <Paper
          elevation={3}
          sx={{
            p: 2,
            width: '100%',
            mb: 4,
            textAlign: 'center',
            bgcolor: 'primary.main',
            color: 'white',
          }}
        >
          <Typography variant="h4" component="h1">
            AgentCore Assistant
          </Typography>
        </Paper>

        <Card sx={{ width: '100%' }}>
          <CardContent>
            <Typography variant="h5" component="h2" gutterBottom>
              Sign In
            </Typography>

            {(error || authError) && (
              <Alert severity="error" sx={{ mb: 2 }}>
                {error || authError}
              </Alert>
            )}

            <form onSubmit={handleSubmit(onSubmit)}>
              <Controller
                name="username"
                control={control}
                rules={{ required: 'Username is required' }}
                render={({ field }) => (
                  <TextField
                    {...field}
                    label="Username"
                    variant="outlined"
                    fullWidth
                    margin="normal"
                    error={!!errors.username}
                    helperText={errors.username?.message}
                    disabled={loading}
                  />
                )}
              />

              <Controller
                name="password"
                control={control}
                rules={{ required: 'Password is required' }}
                render={({ field }) => (
                  <TextField
                    {...field}
                    label="Password"
                    type="password"
                    variant="outlined"
                    fullWidth
                    margin="normal"
                    error={!!errors.password}
                    helperText={errors.password?.message}
                    disabled={loading}
                  />
                )}
              />

              {newPasswordRequired && (
                <>
                  <Alert severity="info" sx={{ mt: 2 }}>
                    Choose a new password to finish signing in: at least 12 characters, with
                    upper and lower case letters, a number and a symbol.
                  </Alert>
                  <Controller
                    name="newPassword"
                    control={control}
                    rules={{ required: 'New password is required' }}
                    render={({ field }) => (
                      <TextField
                        {...field}
                        label="New password"
                        type="password"
                        autoComplete="new-password"
                        variant="outlined"
                        fullWidth
                        margin="normal"
                        error={!!errors.newPassword}
                        helperText={errors.newPassword?.message}
                        disabled={loading}
                      />
                    )}
                  />
                </>
              )}

              <Button
                type="submit"
                variant="contained"
                color="primary"
                fullWidth
                size="large"
                sx={{ mt: 2 }}
                disabled={loading}
              >
                {loading ? (
                  <CircularProgress size={24} />
                ) : newPasswordRequired ? (
                  'Set Password and Sign In'
                ) : (
                  'Sign In'
                )}
              </Button>
            </form>
          </CardContent>
        </Card>
      </Box>
    </Container>
  );
};

export default Login;
