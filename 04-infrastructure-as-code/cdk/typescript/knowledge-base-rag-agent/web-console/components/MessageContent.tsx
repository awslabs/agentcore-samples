import React from 'react';
import { Box, Typography } from '@mui/material';
import ReactMarkdown from 'react-markdown';

export interface MessageContentProps {
  role: 'user' | 'assistant' | string;
  content: string;
}

/**
 * Renders one chat message. The agent answers in Markdown, so its replies
 * are rendered as Markdown; the user's own text is shown as typed.
 *
 * Raw HTML in a reply is not rendered (skipHtml), and react-markdown drops
 * unsafe link protocols such as javascript:, so a reply that echoes
 * knowledge base content can't inject markup or scripts.
 */
export default function MessageContent({ role, content }: MessageContentProps) {
  if (role === 'user') {
    return (
      <Typography variant="body1" sx={{ whiteSpace: 'pre-wrap' }}>
        {content}
      </Typography>
    );
  }
  return (
    <Box
      data-testid="markdown-message"
      sx={{
        typography: 'body1',
        '& > :first-of-type': { mt: 0 },
        '& > :last-child': { mb: 0 },
        '& p': { my: 1 },
        '& ul, & ol': { my: 1, pl: 3 },
        '& li': { my: 0.25 },
        '& h1, & h2, & h3, & h4': { mt: 2, mb: 1, fontSize: '1.05rem', fontWeight: 600 },
        '& code': {
          fontFamily: 'monospace',
          fontSize: '0.9em',
          bgcolor: 'grey.200',
          px: 0.5,
          borderRadius: 0.5,
        },
        '& pre': { bgcolor: 'grey.200', p: 1.5, borderRadius: 1, overflowX: 'auto' },
        '& pre code': { bgcolor: 'transparent', p: 0 },
        '& blockquote': {
          borderLeft: 3,
          borderColor: 'grey.400',
          pl: 1.5,
          ml: 0,
          color: 'text.secondary',
        },
      }}
    >
      <ReactMarkdown
        skipHtml
        components={{
          a: ({ children, href }) => (
            <a href={href} target="_blank" rel="noopener noreferrer">
              {children}
            </a>
          ),
        }}
      >
        {content}
      </ReactMarkdown>
    </Box>
  );
}
