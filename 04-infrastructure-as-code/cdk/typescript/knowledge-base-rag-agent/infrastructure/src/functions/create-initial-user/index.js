const { CognitoIdentityProviderClient, AdminCreateUserCommand } = require('@aws-sdk/client-cognito-identity-provider');
const { SecretsManagerClient, GetSecretValueCommand } = require('@aws-sdk/client-secrets-manager');

exports.handler = async (event) => {
  // Log only what identifies the request: the event also carries the
  // pre-signed ResponseURL, which anyone holding it could use to answer
  // CloudFormation for this resource.
  console.log('Request:', JSON.stringify({
    RequestType: event.RequestType,
    LogicalResourceId: event.LogicalResourceId,
    RequestId: event.RequestId,
  }));

  const { RequestType, PhysicalResourceId } = event;
  const { UserPoolId, Username, Email, PasswordSecretArn } = event.ResourceProperties;
  
  const resourceId = PhysicalResourceId || `InitialUser-${Username}`;
  
  if (RequestType === 'Delete') {
    console.log('Delete request - no action needed for user creation');
    return { PhysicalResourceId: resourceId };
  }
  
  if (RequestType === 'Create' || RequestType === 'Update') {
    try {
      const cognito = new CognitoIdentityProviderClient({ region: process.env.AWS_REGION });
      const secretsManager = new SecretsManagerClient({ region: process.env.AWS_REGION });
      
      // Retrieve password from Secrets Manager
      let temporaryPassword;
      try {
        const secretResponse = await secretsManager.send(new GetSecretValueCommand({
          SecretId: PasswordSecretArn,
        }));
        
        const secretData = JSON.parse(secretResponse.SecretString);
        temporaryPassword = secretData.password;
        console.log('Successfully retrieved password from Secrets Manager');
      } catch (error) {
        console.error('Error retrieving password from Secrets Manager:', error);
        throw new Error('Failed to retrieve password from Secrets Manager');
      }
      
      // Create the user
      const createUserParams = {
        UserPoolId: UserPoolId,
        Username: Username,
        UserAttributes: [
          {
            Name: 'email',
            Value: Email,
          },
          {
            Name: 'email_verified',
            Value: 'true',
          },
        ],
        TemporaryPassword: temporaryPassword,
        MessageAction: 'SUPPRESS', // Don't send welcome email
      };
      
      try {
        await cognito.send(new AdminCreateUserCommand(createUserParams));
        console.log(`User ${Username} created successfully`);
      } catch (error) {
        if (error.name === 'UsernameExistsException') {
          console.log(`User ${Username} already exists, skipping creation`);
        } else {
          throw error;
        }
      }
      
      // The password stays temporary: Cognito makes the user choose a new
      // one at first sign-in, so the copy in Secrets Manager stops working.

      return {
        PhysicalResourceId: resourceId,
        Data: {
          Username: Username,
          Email: Email,
          // Never return the password in the response data
        },
      };
    } catch (error) {
      console.error('Error creating user:', error);
      throw error;
    }
  }
  
  throw new Error(`Unsupported request type: ${RequestType}`);
};