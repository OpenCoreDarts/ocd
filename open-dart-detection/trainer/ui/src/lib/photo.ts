/** A photo for a QR scan (Player ID, guest pass reply): the camera's picture shrunk to 1200 px on
 *  its long side and re-encoded as JPEG, base64 without the data-URL prefix. A QR code reads fine
 *  at that size, and the board never has to take in or decode a full camera frame.*/
export async function photoToJpegBase64(file: Blob): Promise<string> {
  const url=URL.createObjectURL(file);
  try{
    const im=new Image(); im.src=url; await im.decode();
    const scale=Math.min(1,1200/Math.max(im.naturalWidth,im.naturalHeight));
    const cv=document.createElement('canvas');
    cv.width=Math.round(im.naturalWidth*scale); cv.height=Math.round(im.naturalHeight*scale);
    const g=cv.getContext('2d');
    if(!g) throw new Error('no 2d canvas');
    g.drawImage(im,0,0,cv.width,cv.height);
    return cv.toDataURL('image/jpeg',0.85).split(',')[1];
  }finally{ URL.revokeObjectURL(url); }
}
