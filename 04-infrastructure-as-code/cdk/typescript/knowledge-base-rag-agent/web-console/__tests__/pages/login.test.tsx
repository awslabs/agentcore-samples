/**
 * Login: the initial user's temporary password must be replaced at first
 * sign-in, so the page asks for a new one when Cognito requires it.
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const signIn = jest.fn();
const completeNewPassword = jest.fn();
jest.mock('../../contexts/AuthContext', () => ({
  useAuth: () => ({
    isAuthenticated: false,
    isLoading: false,
    signIn,
    completeNewPassword,
    error: null,
  }),
}));

import Login from '../../pages/login';

const fill = (label: RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

describe('Login', () => {
  beforeEach(() => jest.clearAllMocks());

  it('asks for a new password when Cognito requires one, then completes sign-in', async () => {
    signIn.mockResolvedValue({ success: false, newPasswordRequired: true });
    completeNewPassword.mockResolvedValue({ success: true });
    render(<Login />);

    expect(screen.queryByLabelText(/new password/i)).not.toBeInTheDocument();
    fill(/^username/i, 'admin@example.com');
    fill(/^password/i, 'Temporary-Pass-1');
    fireEvent.click(screen.getByRole('button', { name: /sign in/i }));

    await waitFor(() => expect(screen.getByLabelText(/new password/i)).toBeInTheDocument());
    expect(signIn).toHaveBeenCalledWith('admin@example.com', 'Temporary-Pass-1');

    fill(/new password/i, 'A-Brand-New-Pass-2');
    fireEvent.click(screen.getByRole('button', { name: /set password and sign in/i }));
    await waitFor(() => expect(completeNewPassword).toHaveBeenCalledWith('A-Brand-New-Pass-2'));
    expect(signIn).toHaveBeenCalledTimes(1);
  });

  it('shows an error for a wrong password, without asking for a new one', async () => {
    signIn.mockResolvedValue({ success: false });
    render(<Login />);
    fill(/^username/i, 'admin@example.com');
    fill(/^password/i, 'wrong');
    fireEvent.click(screen.getByRole('button', { name: /sign in/i }));
    await waitFor(() =>
      expect(screen.getByText(/invalid username or password/i)).toBeInTheDocument()
    );
    expect(screen.queryByLabelText(/new password/i)).not.toBeInTheDocument();
  });
});
