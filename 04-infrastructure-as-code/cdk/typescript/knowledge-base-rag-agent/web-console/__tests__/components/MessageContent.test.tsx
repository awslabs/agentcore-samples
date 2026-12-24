import { render, screen } from '@testing-library/react';
import MessageContent from '../../components/MessageContent';

describe('MessageContent', () => {
  it('renders agent replies as Markdown, not raw syntax', () => {
    const { container } = render(
      <MessageContent
        role="assistant"
        content={'**What AgentCore is**\n\n- Containerized runtime\n- Framework agnostic'}
      />
    );
    expect(container.querySelector('strong')).toHaveTextContent('What AgentCore is');
    expect(container.querySelectorAll('ul > li')).toHaveLength(2);
    expect(container.textContent).not.toContain('**');
    expect(container.textContent).not.toMatch(/^- /m);
  });

  it('shows user messages exactly as typed', () => {
    render(<MessageContent role="user" content={'**not bold** and - dash'} />);
    expect(screen.getByText('**not bold** and - dash')).toBeInTheDocument();
  });

  it('does not render raw HTML or script links from a reply', () => {
    const { container } = render(
      <MessageContent
        role="assistant"
        content={
          '<img src=x onerror="alert(1)"> [click](javascript:alert(1)) [docs](https://aws.amazon.com)'
        }
      />
    );
    expect(container.querySelector('img')).toBeNull();
    const links = Array.from(container.querySelectorAll('a'));
    expect(links.map(a => a.getAttribute('href'))).not.toContain('javascript:alert(1)');
    const docs = links.find(a => a.textContent === 'docs');
    expect(docs).toHaveAttribute('href', 'https://aws.amazon.com');
    expect(docs).toHaveAttribute('rel', 'noopener noreferrer');
  });
});
