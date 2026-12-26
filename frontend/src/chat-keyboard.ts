// Android Chrome can pan the visual viewport without resizing the layout.
const viewport = window.visualViewport
if (viewport) {
  const phone = window.matchMedia('(max-width: 710px)')
  let activeChat: HTMLElement | null = null
  let restingHeight = viewport.height

  function restore() {
    if (!activeChat) return
    activeChat.classList.remove('keyboard-open')
    activeChat.style.removeProperty('--keyboard-height')
    activeChat.style.removeProperty('--keyboard-top')
    activeChat = null
  }

  function resizeChat() {
    if (!viewport) return
    const input = document.activeElement
    const chat = input?.matches('.scenario-composer input, .composer input')
      ? input.closest<HTMLElement>('.scenario-chat, .chat') : null
    if (chat !== activeChat) restore()
    if (!phone.matches || !chat || viewport.scale !== 1 || restingHeight - viewport.height < 100) {
      restore()
      if (!chat || viewport.height > restingHeight) restingHeight = viewport.height
      return
    }
    activeChat = chat
    chat.style.setProperty('--keyboard-height', viewport.height + 'px')
    chat.style.setProperty('--keyboard-top', viewport.offsetTop + 'px')
    chat.classList.add('keyboard-open')
    const messages = chat.querySelector('.scenario-transcript, .messages')
    if (messages) messages.scrollTop = messages.scrollHeight
  }

  viewport.addEventListener('resize', resizeChat)
  viewport.addEventListener('scroll', resizeChat)
  document.addEventListener('focusin', resizeChat)
  document.addEventListener('focusout', restore)
}
