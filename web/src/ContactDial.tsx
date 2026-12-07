import { useState } from 'react';
import { createPortal } from 'react-dom';
import { QRCodeSVG } from 'qrcode.react';
import { dialNumbers } from './contact-phone';
import { Icon, Modal } from './shared';
import './contact-dial.css';

export default function ContactDial({ label, value }: { label: string; value: string }) {
  const numbers = dialNumbers(value);
  const [selection, setSelection] = useState<string | null>(null);
  const number = selection === null ? null : numbers.includes(selection) ? selection : numbers[0];
  const title = label + '拨号二维码';
  return (
    <>
      <button
        type="button"
        className="icon-btn contact-dial-button"
        aria-label={'查看' + title}
        aria-haspopup="dialog"
        title={numbers.length ? title : '未填写可拨打的电话号码'}
        disabled={!numbers.length}
        onClick={() => setSelection(numbers[0])}
      >
        <Icon name="qrCode" size={16} />
      </button>
      {number &&
        createPortal(
          <Modal title={title} onClose={() => setSelection(null)} className="contact-dial-dialog">
            <div className="modal-body contact-dial-content">
              {numbers.length > 1 && (
                <label className="field">
                  <span>电话号码</span>
                  <select value={number} onChange={(event) => setSelection(event.target.value)}>
                    {numbers.map((option) => (
                      <option key={option}>{option}</option>
                    ))}
                  </select>
                </label>
              )}
              <QRCodeSVG
                className="contact-dial-code"
                value={'tel:' + number}
                size={210}
                marginSize={4}
                title={'拨打 ' + number + ' 的二维码'}
              />
              <strong>{number}</strong>
              <p>用手机相机扫码，确认拨打。</p>
            </div>
          </Modal>,
          document.body,
        )}
    </>
  );
}
